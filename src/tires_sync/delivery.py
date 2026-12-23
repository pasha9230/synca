"""«Доставки»: the runs of a driver (the owner 2026-12-17, the mockup 5 «Водитель», step 1; plans/2026-12-17-mockups/driver.html).

The office (section «Заказы», «менять») puts the orders to carry on a driver's day: «Нужно отвезти» are the orders «Заказ оформлен» /
«Едет на точку» that go to a point (ours or a B2B partner's «Пункт B2B-партнёра») or to a B2B client's address (shop_order way «delivery»); an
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

STATUSES = {"planned": "Ждёт", "picked": "Забрал", "delivered": "Доставлено", "partial": "Частично / не принял", "car": "В машине"}
OPEN = ("planned", "picked")                       # on the run, not delivered yet
IN_CAR = ("picked", "partial", "car")              # the tyres lie in the driver's car (step 2): taken, not handed over
CAR = "car"                                        # the rest of an order a client took in part, kept in the car (not a stop of the run)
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
            out[cid] = {"key": "p%d" % point_id, "kind": "b2b_point" if partner else "point", "point_id": point_id,
                        "title": legal.get(partner) or names.get(partner) or pname if partner else pname, "point": pname,
                        "address": address or "", "phone": mphone or "", "contact": mname or "", "map": map_url or "", "hours": hours or "",
                        "login": partner or ""}
    return out


KIND_WORDS = {"point": "точка", "b2b_point": "пункт B2B-партнёра", "client": "B2B · адрес клиента"}


def _moscow_today() -> str:
    from datetime import datetime, timedelta
    return (datetime.utcnow() + timedelta(hours=3)).date().isoformat()


def _busy(conn, today: str) -> set:
    """The orders on a run of today or later not delivered yet (any driver). A run of a past day not delivered is «late» (an alert) and
    the order is back in «Нужно отвезти»: a new run takes it off the old one (assign)."""
    return {r[0] for r in conn.execute("SELECT order_id FROM delivery WHERE removed_at = '' AND ((day >= ? AND status IN (%s)) OR status = ?)"
                                       % ",".join("?" * len(OPEN)), (today,) + OPEN + (CAR,))}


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
    if r["status"] == CAR:
        raise DeliveryError("Это остаток в машине водителя: отметьте «Оставил на ОТХ точки» (здесь или в панели водителя).")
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
        "SELECT %s FROM delivery WHERE driver = ? AND day = ? AND removed_at = '' AND status != 'car' ORDER BY position, id" % ", ".join(FIELDS),
        (driver, day))]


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
    cache: dict = {}
    for n, stop in enumerate(out.values(), start=1):
        stop["n"] = n
        stop["done"] = all(r["status"] == "delivered" for r in stop["rows"])
        stop["open"] = any(r["status"] in OPEN for r in stop["rows"])
        stop["money"] = stop_money(conn, stop, cache)
        result.append(stop)
    return result


def stop_of(conn, driver: str, delivery_id) -> Optional[dict]:
    """The stop a row of the driver is in (his own only); None: not his or no such row."""
    r = row(conn, delivery_id)
    if r is None or r["removed_at"] or r["driver"] != users.normalize(driver):
        return None
    return next((s for s in stops(conn, r["driver"], r["day"]) if any(x["id"] == r["id"] for x in s["rows"])), None)


def stop_money(conn, stop: dict, cache: Optional[dict] = None) -> dict:
    """What the driver may take at the stop and bring to Касса (the owner 2026-12-18: the clients never pay the driver for the orders; he
    takes what they owe Касса): {"due" (all of it), "orders": [{id, label, due}] — the B2B client's orders not paid (all of its orders, the
    oldest first: b2b_money), "sources": [{key, label, due, ident}]} — «point»: what our point owes Касса (money_cash.debtors: its card,
    the cash it keeps); «b2b_cash»: the cash of a partner's hand-outs (b2b_cash); «orders»: the client's debt for its orders."""
    from . import b2b_cash, b2b_money, money_cash
    cache = {} if cache is None else cache
    out = {"due": 0.0, "orders": [], "sources": []}

    def add(key, label, due, ident):
        if due >= CENT:
            out["sources"].append({"key": key, "label": label, "due": round(due, 2), "ident": ident})
            out["due"] = round(out["due"] + due, 2)
    if stop["kind"] == "point" and stop.get("point_id"):
        if "debtors" not in cache:
            main = cache.get("main_login", "owner")
            cache["roles"], cache["debtors"] = money_cash.roles(conn, main), money_cash.debtors(conn, main_login=main)
        groups = []                                    # the point's receivers: its own logins, else «point:<id>» (finance_recipients)
        for key in point_receivers(conn, stop["point_id"]):
            role = cache["roles"].get(key)
            if role and role["kind"] == "point" and role["key"] not in groups:
                groups.append(role["key"])
        for group in groups:
            found = next((d for d in cache["debtors"] if d["key"] == group), None)
            label = "Точка «%s» должна кассе" % stop["title"] + ("" if len(groups) == 1 else " (%s)" % (found or {}).get("label", group))
            add(POINT_SOURCE + group, label, found["owed"] if found else 0.0, "point:%s" % group)
    login = stop.get("login") or ""
    if stop["kind"] == "b2b_point" and login:
        found = b2b_cash.owed_of(conn, login)
        add("b2b_cash", "Наличные партнёра за выдачу", found["due"] if found else 0.0, "b2b_cash:%s" % login)
    if stop["kind"] in ("client", "b2b_point") and login:
        for o in sorted(b2b_money.orders(conn, login), key=lambda o: o["id"]):
            if o["state"] != "cancelled" and o["due"] >= CENT:
                out["orders"].append({"id": o["id"], "label": str(o["id"]), "due": o["due"]})
        add("orders", "Клиент должен за заказы", sum(o["due"] for o in out["orders"]), "orders:%s" % login)
    return out


POINT_SOURCE = "point|"


def point_receivers(conn, point_id: int) -> List[str]:
    """Who takes the money of a point in «Получатели денег»: «point:<id>» and the logins of the point (finance_recipients._base)."""
    return ["point:%d" % int(point_id)] + [r[0] for r in conn.execute(
        "SELECT login FROM panel_user_role WHERE role = 'point' AND point_id = ? ORDER BY login", (int(point_id),))]


def _collect_total(found: List[dict]) -> float:
    """What the stops of a day hold to take, each debt once (a client at two addresses, a point twice)."""
    seen = {}
    for stop in found:
        for src in stop["money"]["sources"]:
            seen[src["ident"]] = src["due"]
    return round(sum(seen.values()), 2)


def summary(conn, driver: str, day: str) -> dict:
    """The head of «Сегодня»: stops, done, pieces, to collect (the B2B debts of the open stops)."""
    found = stops(conn, driver, day)
    return {"stops": len(found), "done": sum(s["done"] for s in found), "pieces": sum(s["pieces"] for s in found),
            "collect": _collect_total(found),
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


def split_row(conn, order_id: int, rest: int, came: int, total: int, now: str, author: str) -> None:
    """«Получил частично» (order_arrive.arrive, in its transaction; pressed by the point or by the driver at the stop): the row of the run
    that carried the order is delivered, the rest stays with the driver — a row «Забрал» of the same day («В машине», «На водителе»): he
    delivers it later, else it is late and goes to «Нужно отвезти» as any order. An order on no run: the rest is simply on the way."""
    r = conn.execute("SELECT id, day, driver, position FROM delivery WHERE order_id = ? AND removed_at = '' AND status IN ('planned', 'picked', "
                     "'partial') ORDER BY day DESC, id DESC LIMIT 1", (int(order_id),)).fetchone()
    if r is None:
        return
    conn.execute("UPDATE delivery SET status = 'delivered', done_at = ?, note = ? WHERE id = ?", (now, "выгружено %d из %d, остаток — заказ №%d" % (
        came, total, rest), r[0]))
    conn.execute("INSERT INTO delivery (day, driver, order_id, position, status, note, picked_at, created_at, created_by) VALUES (?,?,?,?,'picked',?,?,?,?)",
                 (r[1], r[2], rest, r[3], "Остаток заказа №%d" % order_id, now, now, author))
    orders.add_event(conn, rest, now, author, "field", "Доставка: остаток у водителя %s" % driver_name(conn, r[2]))


def partial_unload(conn, driver: str, stop: dict, delivery_id, came: Dict, now: str, author: str, names=None) -> int:
    """«Выгрузил часть» at a point (the owner 2026-12-20): the point's «Получил частично» made by the driver. Returns the order of the rest."""
    from . import order_arrive
    if stop["kind"] == "client":
        raise DeliveryError("У клиента по адресу отметьте «Клиент взял часть».")
    r = next((x for x in stop["rows"] if x["id"] == int(delivery_id)), None)
    if r is None or r["status"] not in OPEN or r.get("deleted"):
        raise DeliveryError("Этот заказ уже отмечен: обновите страницу.")
    try:
        return order_arrive.arrive(conn, r["order_id"], came, now, author, names=names)
    except orders.OrderError as err:
        raise DeliveryError(str(err)) from None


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


def take_money(conn, driver: str, stop: dict, amount, way: str, comment, today: str, now: str, author: str, main_login: str,
               source: str = "orders") -> List[tuple]:
    """«Забрал деньги N ₽» (the owner 2026-12-18): the driver takes what the stop owes Касса and owes it himself until «Сдал в кассу».
    «orders»: the sum goes to the client's orders the oldest first, each up to what it owes, a row of «Получено на карту» of the driver for
    each (finance.add_receipt: the client's debt less); «point»: the point's «Сдал в кассу» made by the driver (money_cash.add_handover,
    via_driver: the point's debt less, the money in the driver's hands, not in Касса); «b2b_cash»: the partner's «Получено» by the driver
    (b2b_cash.take_by_driver). More than is owed, a closed period — refused. [(order id or 0, sum)]. Not committed (the hand-overs commit)."""
    from . import b2b_cash, finance, finance_recipients, money_cash
    from .amounts import parse_amount
    if way not in WAYS:
        raise DeliveryError("Как получили: наличные или перевод на карту.")
    try:
        value = round(parse_amount(str(amount or "").strip()), 2)
    except ValueError:
        raise DeliveryError("Сумма: нужно число.") from None
    if value < CENT:
        raise DeliveryError("Сумма: больше нуля.")
    check_driver(conn, driver, main_login)
    stop = dict(stop, money=stop_money(conn, stop, {"main_login": main_login}))      # counted now, by the main login of the panel
    src = next((x for x in stop["money"]["sources"] if x["key"] == source), None)
    if src is None:
        raise DeliveryError("Здесь никто ничего не должен кассе: забирать нечего.")
    if value > src["due"] + CENT:
        raise DeliveryError("Больше долга (%s ₽): впишите сумму не больше." % _rub(src["due"]))
    note = _note(comment)
    text = ("%s: %s%s" % (RECEIPT_MARK, WAYS[way], (" · " + note) if note else ""))[:200]
    if source.startswith(POINT_SOURCE):
        try:
            money_cash.add_handover(conn, source[len(POINT_SOURCE):], today, "%.2f" % value, text, now, author, today, main_login,
                                    via_driver=users.normalize(driver))
        except finance.FinanceError as err:
            raise DeliveryError(str(err)) from None
        _audit(conn, now, author, "delivery_collect", {"driver": driver, "point": stop["point_id"], "amount": value, "way": way})
        return [(0, value)]
    if source == "b2b_cash":
        try:
            b2b_cash.take_by_driver(conn, stop["login"], "%.2f" % value, driver, today, text, now, author)
        except b2b_cash.CashError as err:
            raise DeliveryError(str(err)) from None
        return [(0, value)]
    names = finance_recipients.label_fn(conn, main_login)
    left, parts = value, []
    for o in sorted(stop["money"]["orders"], key=lambda x: x["id"]):
        if left < CENT:
            break
        part = round(min(left, o["due"]), 2)
        try:
            got = finance.add_receipt(conn, today, driver, "%.2f" % part, str(o["id"]), text, now, author, {driver}, names, add_paid=False)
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
    note = _note(note) or "деньги не отдали"
    if not stop["money"]["sources"]:
        raise DeliveryError("Здесь никто ничего не должен кассе: отмечать нечего.")
    for r in stop["rows"]:
        if r.get("deleted"):
            continue
        conn.execute("UPDATE delivery SET money_note = ?, seen_at = '', seen_by = '' WHERE id = ?", (note, r["id"]))
        orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: деньги не отдали — %s" % note, level="yellow")


def _rub(value: float) -> str:
    return "{:,.0f}".format(round(value)).replace(",", " ") if abs(value - round(value)) < CENT else "{:,.2f}".format(value).replace(",", " ")


def collected(conn, driver: str = "", day: str = "") -> List[dict]:
    """The money the drivers took for the B2B orders (their rows of «Получено на карту» made here, not deleted) and from the points and the
    partners (driver_ops): [{driver, day, order_id, amount, way, what}]."""
    where, args = ["r.deleted_at = ''"], []
    if driver:
        where.append("d.driver = ?")
        args.append(users.normalize(driver))
    if day:
        where.append("r.day = ?")
        args.append(day)
    rows = conn.execute("SELECT d.driver, r.day, m.order_id, r.amount, m.way FROM delivery_money m JOIN delivery d ON d.id = m.delivery_id "
                        "JOIN finance_card_receipt r ON r.id = m.receipt_id WHERE %s ORDER BY r.day, m.id" % " AND ".join(where), args)
    out = [{"driver": r[0], "day": r[1], "order_id": r[2], "amount": round(float(r[3]), 2), "way": r[4], "what": "Клиент за заказ №%d" % r[2]}
           for r in rows]
    for o in driver_ops(conn, day or "2000-01-01", day or "2100-01-01"):
        if o["amount"] > 0 and (not driver or o["driver"] == users.normalize(driver)):
            out.append({"driver": o["driver"], "day": o["day"], "order_id": None, "amount": o["amount"], "way": "", "what": o["what"]})
    return sorted(out, key=lambda x: x["day"])


def check_driver(conn, driver: str, main_login: str) -> None:
    """Money through a driver only if «Получатели денег» counts him a person who owes Касса (review 2026-12-18): a participant of
    «Раздел прибыли» or a card of Касса would count the taken money twice (or lose it) in «Деление прибыли» and «Деньги»."""
    from . import money_cash
    role = money_cash.roles(conn, main_login).get(users.normalize(driver))
    if role is not None and (role["kind"] != "person" or role["member"] is not None):
        raise DeliveryError("Водитель привязан к кошельку участника или кассы («Финансы → Деньги → Получатели»): деньги через него "
                            "не записываются. Уберите привязку — и повторите.")


def group_owed(conn, driver: str, main_login: str = "owner") -> float:
    """What the driver owes Касса by his group of «Получатели денег» (merged: the group)."""
    from . import money_cash
    login = users.normalize(driver)
    key = money_cash.roles(conn, main_login).get(login, {}).get("key", login)
    return money_cash.owed_of(conn, key, main_login=main_login)


def hands(conn, driver: str, main_login: str) -> dict:
    """«Мои деньги»: the driver's debt to Касса as «Финансы → Деньги» counts it (money_cash.debtors): {"owed", "ops"}."""
    from . import money_cash
    login = users.normalize(driver)
    key = money_cash.roles(conn, main_login).get(login, {}).get("key", login)      # merged in «Получатели денег»: the group counts
    found = next((d for d in money_cash.debtors(conn, main_login=main_login) if d["key"] in (key, login)), None)
    if found is None:
        return {"owed": 0.0, "ops": [], "key": key}
    return {"owed": found["owed"], "ops": list(reversed(found["ops"]))[:60], "key": key}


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
                    "done": sum(s["done"] for s in found), "collect": _collect_total(found), "got": got,
                    "spent": round(sum(e["amount"] for e in expenses(conn, driver) if e["day"] == day), 2)})
    return sorted(out, key=lambda r: r["name"].lower())


ALERT_TITLES = {"late": "Доставка не выполнена в свой день", "partial": "Водитель: частично / не принял", "money": "Водитель: деньги не отдали",
                "car": "Остаток в машине водителя"}


def _stage_point(conn, order_id) -> tuple:
    """(the code of the order's stage, its point_id): what `alerts` reads of the card, without the whole get_card (its items, client, …)."""
    row = conn.execute("SELECT s.code, c.point_id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
    if row is None:
        raise orders.OrderError("Такого этапа нет.")          # as get_card: no card or no stage
    return row[0], row[1]


def alerts(conn, today: str) -> List[dict]:
    """The alerts of the office, the oldest first: a row of a past day still not delivered («late»), «Частично / не принял» («partial»),
    «Не отдали» («money») — each until «Разобрался» (seen_at) or the row taken off the run. [{id, kind, title, text, order_id, day, at}]."""
    names = _names(conn)
    out = []
    for r in conn.execute("SELECT %s FROM delivery WHERE removed_at = '' AND seen_at = '' AND ((status IN ('planned', 'picked') AND day < ?) "
                          "OR status = 'partial' OR money_note != '' OR (status = 'car' AND day < ?)) AND order_id IN (SELECT id FROM order_card) "
                          "ORDER BY day, position, id" % ", ".join(FIELDS), (today, today)):       # a deleted order: no alert
        r = dict(zip(FIELDS, r))
        who = names.get(r["driver"], r["driver"])
        if r["status"] == "partial":
            kind, text = "partial", "%s, %s: %s" % (who, _ru(r["day"]), r["note"])
        elif r["money_note"]:
            kind, text = "money", "%s, %s: %s" % (who, _ru(r["day"]), r["money_note"])
        elif r["status"] == CAR:
            code, point_id = _stage_point(conn, r["order_id"])
            if code not in CARRY_ROLES or point_id:   # the office moved it: not in the car any more
                continue
            kind, text = "car", "%s: остаток в машине с %s — не оставлен на ОТХ точки" % (who, _ru(r["day"]))
        else:
            if _stage_point(conn, r["order_id"])[0] in ("at_point", "done", "shipped"):     # marked without the driver: it is there
                continue
            kind, text = "late", "%s, рейс %s: заказ не доставлен (%s)" % (who, _ru(r["day"]), STATUSES[r["status"]].lower())
        out.append({"id": r["id"], "kind": kind, "title": ALERT_TITLES[kind], "text": text, "order_id": r["order_id"], "day": r["day"],
                    "at": r["done_at"] or r["picked_at"] or r["created_at"]})
    return out


BELL_ROLES = ("owner", "partner", "chats")


def office_rows(conn, login: str, today: str, alerts_of=None) -> List[dict]:
    """The rows of the bell of the owner, the partner and the operators: the alerts above (computed; the id stays, notify.js rings once).
    `alerts_of(conn, today)`: the alerts as `alerts` gives them (the panel's, counted once per request)."""
    from . import order_notify
    role = "owner" if login in order_notify.owner_logins(conn) else users.get_role(conn, login)["role"]
    if role not in BELL_ROLES:
        return []
    return [{"id": "delivery-%d-%s" % (a["id"], a["kind"]), "order_id": a["order_id"], "at": a["at"], "author": "", "kind": "delivery",
             "level": "yellow", "more": 0, "href": "/deliveries?day=%s" % a["day"], "title": a["title"], "text": a["text"]}
            for a in (alerts_of or alerts)(conn, today)]


# ---- step 2 (the owner 2026-12-18): the money a driver takes, his expenses, the tyres in his car ----------------------------------------

def driver_name(conn, login: str) -> str:
    return _names(conn).get(users.normalize(login), login)


def driver_ops(conn, start: str = "2000-01-01", end: str = "2100-01-01") -> List[dict]:
    """The moves of the drivers' debt to Касса besides their rows of «Получено на карту» (money_cash.debtors adds them): + taken from a
    point (its «Сдал в кассу» via_driver), + taken from a B2B partner (b2b_cash via_driver), − an expense of a run (driver_expense; a row
    deleted in «Финансах» is gone). [{driver, day, what, amount, id, src}]."""
    out = []
    points = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    people = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    for hid, day, receiver, amount, via in conn.execute(
            "SELECT id, day, receiver, amount, via_driver FROM money_handover WHERE deleted_at = '' AND via_driver != '' AND day BETWEEN ? AND ?",
            (start, end)):
        pid = receiver.split(":", 1)[1] if receiver.startswith("point:") else ""
        name = points.get(int(pid), receiver) if pid.isdigit() else people.get(receiver, receiver)
        out.append({"driver": via, "day": day, "what": "Забрал у точки «%s»" % name, "amount": round(float(amount), 2), "id": hid, "src": "drv_point"})
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    for cid, day, login, amount, via in conn.execute(
            "SELECT id, day, login, amount, via_driver FROM b2b_cash WHERE undone_at = '' AND via_driver != '' AND day BETWEEN ? AND ?", (start, end)):
        out.append({"driver": via, "day": day, "what": "Забрал у партнёра «%s» (наличные за выдачу)" % names.get(login, login),
                    "amount": round(float(amount), 2), "id": cid, "src": "drv_b2b"})
    for e in expenses(conn, "", start, end):
        out.append({"driver": e["driver"], "day": e["day"], "what": "Расход: %s (%s)%s" % (e["article"], EXPENSE_SOURCES[e["source"]],
                                                                                         (" · " + e["comment"]) if e["comment"] else ""),
                    "amount": -e["amount"], "id": e["id"], "src": "drv_expense"})
    return sorted(out, key=lambda o: (o["day"], o["src"], o["id"]))


def ledger_rows(conn, start: str, end: str) -> List[dict]:
    """ДДС: the cash a driver took from a B2B partner moves from the cash of the points into the driver's money (where his «Получено на
    карту» lies; «Не указан» by default); his «Сдал в кассу» moves it into «Общая касса» (money_cash.ledger_rows). Касса never counts this
    row (money_cash.classify: «collect»)."""
    rows = conn.execute("SELECT id, day, login, amount, comment, author, via_driver FROM b2b_cash WHERE undone_at = '' AND via_driver != '' "
                        "AND day BETWEEN ? AND ?", (start, end)).fetchall()
    if not rows:
        return []
    from . import finance_dds, finance_ledger as fl, finance_recipients, finance_split
    login_owner = {}
    for m in finance_split.settings(conn)["members"]:
        for login in m["logins"]:
            login_owner.setdefault(login, m["id"])
    rc = finance_recipients.context(conn)
    src = finance_dds.settings(conn)["cash_wallet"]
    out = []
    for cid, day, login, amount, comment, author, via in rows:
        to = finance_recipients.wallet_for(via, login_owner, rc["kept"], rc["resolved"], rc["auto"]) or fl.NONE
        out.append({"src": "collect", "id": cid, "day": day, "kind": "transfer", "amount": round(float(amount), 2), "article": "Сдача наличных с точки",
                    "account": "", "from": src, "to": to, "order_id": None, "comment": "Водитель %s забрал у партнёра %s%s" % (
                        via, login, (" · " + comment) if comment else ""), "file_id": None, "author": author, "in_dds": True,
                    "note": "забрал водитель"})
    return out


EXPENSE_ARTICLES = {"fuel": "Бензин", "parking": "Парковка", "other": "Прочее (доставка)"}
EXPENSE_SOURCES = {"collected": "из собранных денег", "own": "из своих"}


def expenses(conn, driver: str = "", start: str = "2000-01-01", end: str = "2100-01-01") -> List[dict]:
    """The expenses of the runs (not deleted in «Финансах»), the oldest first: [{id, driver, day, article, amount, comment, source, file_id}]."""
    args = [start, end]
    where = ""
    if driver:
        where, args = " AND d.driver = ?", args + [users.normalize(driver)]
    rows = conn.execute("SELECT e.id, d.driver, e.day, e.article, e.amount, e.comment, d.source, e.file_id FROM driver_expense d "
                        "JOIN finance_expense e ON e.id = d.expense_id WHERE e.deleted_at = '' AND e.day BETWEEN ? AND ?%s ORDER BY e.day, e.id"
                        % where, args)
    return [dict(zip(("id", "driver", "day", "article", "amount", "comment", "source", "file_id"), r)) for r in rows]


def add_expense(conn, driver: str, article, amount, source, comment, today: str, now: str, author: str, main_login: str,
                file_id=None) -> int:
    """«Расход рейса» of a driver: a row of «Расходы» (finance.add_expense: a common expense of «Раздел прибыли», no wallet of Касса —
    paid from the driver's hands) and of driver_expense. «из собранных денег»: never more than he holds for Касса now (his debt lessens);
    «из своих»: his debt lessens too, below 0 — «Касса должна водителю». A closed period refuses. Not committed."""
    from . import finance
    from .amounts import parse_amount
    if article not in EXPENSE_ARTICLES:
        raise DeliveryError("Статья: бензин, парковка или прочее.")
    if source not in EXPENSE_SOURCES:
        raise DeliveryError("Из каких денег: из собранных или из своих.")
    try:
        value = round(parse_amount(str(amount or "").strip()), 2)
    except ValueError:
        raise DeliveryError("Сумма: нужно число.") from None
    if value < CENT:
        raise DeliveryError("Сумма: больше нуля.")
    check_driver(conn, driver, main_login)
    if source == "collected":
        held = hands(conn, driver, main_login)["owed"]
        if value > held + CENT:
            raise DeliveryError("Собранных денег на руках %s ₽: впишите не больше или выберите «из своих»." % _rub(max(held, 0.0)))
    note = _note(comment)
    text = "Водитель %s · %s%s" % (driver_name(conn, driver), EXPENSE_SOURCES[source], (" · " + note) if note else "")
    try:
        eid = finance.add_expense(conn, today, EXPENSE_ARTICLES[article], "%.2f" % value, text, now, author, file_id=file_id)
    except finance.FinanceError as err:
        raise DeliveryError(str(err)) from None
    conn.execute("INSERT INTO driver_expense (expense_id, driver, source, at, author) VALUES (?,?,?,?,?)",
                 (eid, users.normalize(driver), source, now, author))
    _audit(conn, now, author, "delivery_expense", {"driver": users.normalize(driver), "expense": eid, "amount": value, "source": source})
    return eid


def oth_points(conn) -> List[dict]:
    """Where a driver may leave tyres on «ОТХ»: our points (not a B2B partner's, not a test one): [{id, name}]."""
    from . import oth_stock
    skip = {r[0] for r in conn.execute("SELECT point_id FROM b2b_point")} | set(oth_stock._test_points(conn))
    return [{"id": r[0], "name": r[1]} for r in conn.execute("SELECT id, name FROM point ORDER BY name") if r[0] not in skip]


def _check_point(conn, point_id) -> int:
    try:
        pid = int(point_id)
    except (TypeError, ValueError):
        raise DeliveryError("Точка: выберите, где оставили шины.") from None
    if pid not in {p["id"] for p in oth_points(conn)}:
        raise DeliveryError("Точка: выберите, где оставили шины.")
    return pid


def partial_issue(conn, driver: str, stop: dict, delivery_id, given: Dict, dest: str, point_id, now: str, author: str, names=None) -> int:
    """«Выдал часть» at a client's address (the owner 2026-12-18): the client took `given` (position → pieces), the order goes to
    «Выполнено» with its sale on them (order_partial.issue, the point's and the office's own partial issue); the rest is a new order —
    «oth»: on «На ОТХ» of the point chosen (the usual rules of ОТХ from then on), «car»: «Едет на точку» with no point, kept in the car
    (a row «В машине» of the driver, «Оставил на ОТХ точки» later). The row of the run is delivered. Returns the order of the rest."""
    from . import order_partial
    if stop["kind"] != "client":
        raise DeliveryError("Частичная выдача — у клиента по адресу. На точке отметьте «Доставил» только то, что выгрузили.")
    r = next((x for x in stop["rows"] if x["id"] == int(delivery_id)), None)
    if r is None or r["status"] not in OPEN or r.get("deleted"):
        raise DeliveryError("Этот заказ уже отмечен: обновите страницу.")
    if dest not in ("oth", "car"):
        raise DeliveryError("Остаток: в машине или оставил на ОТХ точки.")
    pid = _check_point(conn, point_id) if dest == "oth" else None
    try:
        rest = order_partial.issue(conn, r["order_id"], given, now, author, names=names, rest_point=pid, rest_car=dest == "car")
    except orders.OrderError as err:
        raise DeliveryError(str(err)) from None
    left = sum(int(i["qty"]) for i in orders.get_card(conn, rest)["items"])
    where = "в машине" if dest == "car" else "на ОТХ точки «%s»" % next(p["name"] for p in oth_points(conn) if p["id"] == pid)
    note = "выдано частично; остаток %d шт (заказ №%d) — %s" % (left, rest, where)
    conn.execute("UPDATE delivery SET status = 'delivered', done_at = ?, note = ? WHERE id = ?", (now, note, r["id"]))
    orders.add_event(conn, r["order_id"], now, author, "field", "Доставка: водитель выдал часть, " + note)
    if dest == "car":
        conn.execute("INSERT INTO delivery (day, driver, order_id, position, status, note, picked_at, created_at, created_by) VALUES (?,?,?,?,?,?,?,?,?)",
                     (r["day"], users.normalize(driver), rest, r["position"], CAR, "Остаток заказа №%s" % r["label"], now, now, author))
        orders.add_event(conn, rest, now, author, "field", "Доставка: остаток в машине водителя %s" % driver_name(conn, driver))
    else:
        orders.add_event(conn, rest, now, author, "field", "Доставка: водитель оставил на ОТХ точки")
    _audit(conn, now, author, "delivery_partial", {"order": r["order_id"], "rest": rest, "dest": dest, "point": pid})
    conn.commit()
    return rest


def drop_to_oth(conn, delivery_id, point_id, now: str, author: str, driver: str = "") -> int:
    """«Оставил на ОТХ точки X» of a rest in the car (the driver's own, or the office for him): the order gets the point and its arrival
    (the pieces: the point's fee by the rule of a rest of a partial issue, point_arrival), goes to «На ОТХ» (no message, no rule of the
    stage) and lives by the rules of ОТХ. The row «В машине» is delivered. Returns the order. Committed."""
    from . import order_sheet
    r = row(conn, delivery_id)
    if r is None or r["removed_at"] or r["status"] != CAR or (driver and r["driver"] != users.normalize(driver)):
        raise DeliveryError("Этого остатка в машине нет: обновите страницу.")
    pid = _check_point(conn, point_id)
    card = orders.get_card(conn, r["order_id"])
    oth = orders.role_stage(conn, "oth", card)
    if card["stage"].get("code") != "moving" or card.get("point_id") or oth is None:
        raise DeliveryError("Остаток уже не в машине (этап «%s»): обновите страницу." % card["stage"].get("name", ""))
    pieces = sum(int(i["qty"]) for i in card["items"])
    name = next(p["name"] for p in oth_points(conn) if p["id"] == pid)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("UPDATE order_card SET point_id = ?, updated_at = ? WHERE id = ?", (pid, now, card["id"]))
        conn.execute("INSERT INTO order_arrival (order_id, arrived_at, author, point_id, pieces) VALUES (?,?,?,?,?)", (card["id"], now, author, pid, pieces))
        # as order_partial.issue puts a rest straight on «На ОТХ» (no client: never the checks of a client's order, no rule of the stage)
        if conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ?, updated_at = ? WHERE id = ? AND stage_id = ?",
                        (oth["id"], now, now, card["id"], card["stage_id"])).rowcount != 1:
            raise DeliveryError("Остаток только что изменили: обновите страницу.")
        orders.add_event(conn, card["id"], now, author, "stage", "Этап: «%s» → «%s»" % (card["stage"]["name"], oth["name"]))
        orders._start_oth(conn, dict(card, point_id=pid), now, author)
        orders.add_event(conn, card["id"], now, author, "field", "Доставка: водитель %s оставил остаток на ОТХ точки «%s» (%d шт)" % (
            driver_name(conn, r["driver"]), name, pieces))
        conn.execute("UPDATE delivery SET status = 'delivered', done_at = ?, note = ? WHERE id = ?",
                     (now, (r["note"] + " · " if r["note"] else "") + "оставил на ОТХ точки «%s»" % name, r["id"]))
        _audit(conn, now, author, "delivery_drop", {"order": card["id"], "point": pid, "pieces": pieces, "driver": r["driver"]})
        order_sheet.enroll(conn, card["id"], now)
    except orders.OrderError as err:
        conn.rollback()
        raise DeliveryError(str(err)) from None
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return card["id"]


def in_car(conn, driver: str = "") -> List[dict]:
    """What lies in the drivers' cars: the rows taken and not handed over (any day): «Забрал», «Частично / не принял», a rest «В машине».
    [{id, driver, name, day, order_id, label, status, status_word, note, items, pieces, rest (a rest: «Оставил на ОТХ»)}], the oldest first."""
    args: list = list(IN_CAR)
    where = ""
    if driver:
        where, args = " AND driver = ?", args + [users.normalize(driver)]
    found = [dict(zip(FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM delivery WHERE removed_at = '' AND status IN (%s)%s AND order_id IN (SELECT id FROM order_card) ORDER BY day, position, id"
        % (", ".join(FIELDS), ",".join("?" * len(IN_CAR)), where), args)]
    items = _items(conn, [r["order_id"] for r in found])
    names = _names(conn)
    out = []
    for r in found:
        card = orders.get_card(conn, r["order_id"])
        if card["stage"].get("code") not in CARRY_ROLES:              # handed over since (the point's «Приехал», the office): not in the car
            continue
        its = items.get(r["order_id"], [])
        out.append(dict(r, name=names.get(r["driver"], r["driver"]), label=_label(card), stage=card["stage"]["name"], items=its,
                        pieces=sum(i["qty"] for i in its), status_word=STATUSES.get(r["status"], r["status"]), rest=r["status"] == CAR))
    return out


def car_orders(conn) -> Dict[int, str]:
    """Order → the name of the driver whose car holds its tyres (stock_places: «На водителе»)."""
    names = _names(conn)
    return {r[0]: names.get(r[1], r[1]) for r in conn.execute(
        "SELECT d.order_id, d.driver FROM delivery d JOIN order_card c ON c.id = d.order_id JOIN order_stage s ON s.id = c.stage_id "
        "WHERE d.removed_at = '' AND d.status IN (%s) AND COALESCE(s.role, '') IN (%s)" % (",".join("?" * len(IN_CAR)), ",".join("?" * len(CARRY_ROLES))),
        IN_CAR + CARRY_ROLES)}
