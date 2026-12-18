"""«Места хранения» (the owner 2026-12-02, step 2 of the system map): one view of where every tyre lies — read where it already lives,
never copied, nothing of the existing rules changed (as the calendar, due_calendar). The places (KINDS):

- supplier: the stock of the last unload of a supplier (catalog_item.last_stock of a position it still lists: catalog_archive.record);
- oth: our tyres kept at a point — the positions of the orders on «На ОТХ» / «Согласование возврата» / «На возврат» until the act МХ-3
  (order_oth.stock) and «Свой остаток (ОТХ)» entered by hand (oth_stock.manual_rows); `sale` is what the feed and «Взять с ОТХ» count of it
  (oth_stock._rows: no agreed return, no «На возврат»);
- transit: the positions of the orders on a stage of the role «Заказ оформлен» / «Едет на точку» (orders.ROLES, any funnel);
- driver: those of them a driver took and has not handed over yet (delivery.car_orders, the owner 2026-12-18: «на водителе»);
- at_point: the positions of the orders on «На точке», and the tyres taken from OTH into an order not closed yet (order_item_oth: they lie
  at the point already);
- own: «Свой склад» — only with «Модуль: Свой склад» on (OWN_KEY, off by default): the places and moves of stock_place / stock_move.

The test points (oth_stock._test_points) and the point's own goods (orders.POINT_GOODS) are left out. Nothing of the feed, the prices, the money
nor the points reads this module: the own warehouse changes nothing but its own rows."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from . import store

KINDS = {"supplier": "Поставщик", "oth": "ОТХ у точки", "transit": "В пути", "driver": "На водителе", "at_point": "На точке под заказ",
         "own": "Свой склад"}
OWN_KEY = "stock_own_module"                       # app_state: «1» — «Модуль: Свой склад» on (Настройки → Модули)
TRANSIT_ROLES = ("placed", "moving")
AT_POINT_ROLES = ("at_point",)
OPEN_ROLES = ("from_point", "new", "talk", "wait", "placed", "moving", "at_point")     # an order not closed: its tyres taken from OTH lie at the point
OTH_STATUS = {"oth": "На ОТХ", "return_agree": "Согласование возврата", "return_given": "На возврат"}
SEASONS = {"winter": "Зима", "summer": "Лето", "all": "Всесезон"}
MOVE_KINDS = {"in": "Приход", "out": "Расход", "move": "Перемещение", "count": "Инвентаризация"}
MAX_QTY = 10000
NAME_MAX = 60
NOTE_MAX = 200
_SIZE = re.compile(r"(\d{3})\s*/\s*(\d{2})\s*[A-ZА-Я]*\s*R?\s*(\d{2})", re.IGNORECASE)
_NOISE = re.compile(r"[\s/\-.,r]")


class StockError(ValueError):
    pass


# ---- the module switch -----------------------------------------------------------------------------------------------------------------

def own_on(conn) -> bool:
    return (store.get_state(conn, OWN_KEY) or "") == "1"


def set_own_on(conn, on: bool, now: str, author: str) -> bool:
    """«Модуль: Свой склад»; audited. True if it changed. Off keeps the rows (on again shows them as they were)."""
    if own_on(conn) == bool(on):
        return False
    if on:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '1')", (OWN_KEY,))
    else:
        conn.execute("DELETE FROM app_state WHERE key = ?", (OWN_KEY,))
    store.write_audit(conn, now, author, "stock_own_module", {"on": bool(on)})
    conn.commit()
    return True


# ---- what a position is ----------------------------------------------------------------------------------------------------------------

def size_of(width, height, diameter) -> str:
    try:
        w, h, d = int(width or 0), int(height or 0), int(diameter or 0)
    except (TypeError, ValueError):
        return ""
    return "%d/%d R%d" % (w, h, d) if w and h and d else ""


def size_in(name: str) -> str:
    found = _SIZE.search(str(name or ""))
    return "%s/%s R%s" % found.groups() if found else ""


def size_key(text: str) -> str:
    """«205/55 R16», «205/55R16», «205 55 16» → «2055516» (the search by size)."""
    return _NOISE.sub("", str(text or "").lower())


_INFO_SQL = ("SELECT c.goods_id, c.supplier_id, c.last_stock, c.gone_since, json_extract(c.data, '$.code'), json_extract(c.data, '$.name_orig'), "
             "json_extract(c.data, '$.name'), json_extract(c.data, '$.brand_raw'), json_extract(c.data, '$.brand_key'), json_extract(c.data, '$.season'), "
             "json_extract(c.data, '$.width'), json_extract(c.data, '$.height'), json_extract(c.data, '$.diameter') FROM catalog_item c")


def _info_row(r) -> dict:
    return {"goods_id": r[0], "supplier_id": r[1], "stock": int(r[2] or 0), "gone": bool(r[3]), "code": r[4] or "",
            "name": r[5] or r[6] or "", "brand": r[7] or r[8] or "", "brand_key": r[8] or "", "season": r[9] or "",
            "size": size_of(r[10], r[11], r[12])}


def _catalog(conn, goods: Optional[Iterable[str]] = None, live: bool = False) -> Dict[str, dict]:
    """goods_id → what the supplier's card says of it (catalog_item); `goods` narrows (None: every position; with `live` only those the
    supplier lists now with stock — not the whole archive of the gone ones)."""
    try:
        if goods is None:
            sql = _INFO_SQL + (" WHERE c.gone_since = '' AND c.last_stock > 0" if live else "")
            return {r[0]: _info_row(r) for r in conn.execute(sql)}
        wanted = sorted({str(g) for g in goods if g})
        out = {}
        for at in range(0, len(wanted), 500):
            part = wanted[at:at + 500]
            for r in conn.execute(_INFO_SQL + " WHERE c.goods_id IN (%s)" % ",".join("?" * len(part)), part):
                out[r[0]] = _info_row(r)
        return out
    except sqlite3.OperationalError:                       # a base without the archive
        return {}


def _row(kind: str, place: str, goods_id: str, qty: int, **more) -> dict:
    out = {"kind": kind, "kind_label": KINDS[kind], "place": place, "point_id": None, "goods_id": str(goods_id or ""), "code": "", "name": "",
           "brand": "", "size": "", "season": "", "qty": int(qty), "order_id": None, "number": "", "status": "", "href": "", "sale": None}
    out.update(more)
    return out


# ---- the places ------------------------------------------------------------------------------------------------------------------------

def _supplier_rows(conn, cards: Dict[str, dict]) -> List[dict]:
    from . import connections
    names = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
    off = connections.suppliers_off(conn)                 # a supplier switched off: its stock is in no place (2026-12-09)
    out = []
    for info in cards.values():
        if info["gone"] or info["stock"] <= 0 or info["supplier_id"] in off:
            continue
        out.append(_row("supplier", names.get(info["supplier_id"], "Поставщик %d" % info["supplier_id"]), info["goods_id"], info["stock"],
                        status="остаток выгрузки", href="/catalog/item/%s" % info["goods_id"]))
    return out


_OTH_ANY = ("SELECT 1 FROM order_item i JOIN order_card c ON c.id = i.order_id JOIN order_stage s ON s.id = c.stage_id "
            "WHERE s.code IN ('oth', 'return_agree', 'return_given') AND i.qty >= 1 AND i.goods_id IN (%s) LIMIT 1")


def _oth_rows(conn, goods, test) -> List[dict]:
    from . import order_oth, orders, oth_stock
    try:
        wanted = sorted(goods or ())
        if goods is not None and (not wanted or len(wanted) <= 500 and conn.execute(_OTH_ANY % ",".join("?" * len(wanted)), wanted).fetchone() is None):
            stock = []                                     # a card: none of its positions is on ОТХ — the whole stock is not read
        else:
            stock = order_oth.stock(conn)["stock"]
    except sqlite3.OperationalError:
        return []
    sale: Dict[int, int] = {}
    for r in (oth_stock._rows(conn, manual=False) if stock else []):
        sale[r["item_id"]] = sale.get(r["item_id"], 0) + int(r["qty"])
    out = []
    for r in stock:
        if not r["goods_id"] or r["goods_id"] == orders.POINT_GOODS or r["point_id"] in test or int(r["qty"]) <= 0:
            continue
        if goods is not None and r["goods_id"] not in goods:
            continue
        out.append(_row("oth", "ОТХ · %s" % (r["point"] or "точка не указана"), r["goods_id"], int(r["qty"]), point_id=r["point_id"],
                        code=r["code"] or "", name=r["name"] or "", order_id=r["order_id"], status=OTH_STATUS.get(r["stage_code"], ""),
                        href="/orders/%d" % r["order_id"], sale=sale.get(r["item_id"], 0)))
    for r in oth_stock.manual_rows(conn):
        if goods is not None and r["goods_id"] not in goods:
            continue
        out.append(_row("oth", "ОТХ · %s" % (r["point"] or "точка не указана"), r["goods_id"], int(r["qty"]), point_id=r["point_id"],
                        status="Свой остаток (вручную)", href="/catalog/item/%s" % r["goods_id"], sale=int(r["qty"])))
    return out


_ORDER_SQL = ("SELECT i.id, i.order_id, i.goods_id, i.code, i.name, i.brand_key, i.season, i.qty, c.point_id, COALESCE(p.name, ''), "
              "c.webmim_number, s.role, s.name, EXISTS (SELECT 1 FROM order_item_oth t WHERE t.item_id = i.id AND t.undone_at = '') "
              "FROM order_item i JOIN order_card c ON c.id = i.order_id JOIN order_stage s ON s.id = c.stage_id LEFT JOIN point p ON p.id = c.point_id "
              "WHERE s.role IN (%s) AND i.qty >= 1 AND i.goods_id != ?" % ",".join("?" * len(OPEN_ROLES)))


def _order_rows(conn, goods, test) -> List[dict]:
    from . import orders
    sql, args = _ORDER_SQL, list(OPEN_ROLES) + [orders.POINT_GOODS]
    if goods is not None:
        wanted = sorted(goods)
        if not wanted:
            return []
        if len(wanted) <= 500:                             # a card: only its positions
            sql, args = sql + " AND i.goods_id IN (%s)" % ",".join("?" * len(wanted)), args + wanted
    try:
        rows = conn.execute(sql + " ORDER BY c.id, i.id", args).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    from . import delivery
    cars = delivery.car_orders(conn)
    for (item_id, order_id, goods_id, code, name, brand, season, qty, point_id, point, number, role, stage, from_oth) in rows:
        if not goods_id or point_id in test or (goods is not None and goods_id not in goods):
            continue
        where = point or "точка не выбрана"
        common = dict(point_id=point_id, code=code or "", name=name or "", brand=brand or "", season=season or "", order_id=order_id,
                      number=str(number or order_id), href="/orders/%d" % order_id)
        if from_oth:
            out.append(_row("at_point", "На точке · %s" % where, goods_id, qty, status="взято с ОТХ · этап «%s»" % stage, **common))
        elif role in TRANSIT_ROLES and order_id in cars:
            out.append(_row("driver", "На водителе · %s" % cars[order_id], goods_id, qty, status="этап «%s»%s" % (
                stage, "" if point_id else " · остаток в машине"), **common))
        elif role in TRANSIT_ROLES:
            out.append(_row("transit", "В пути → %s" % where, goods_id, qty, status="этап «%s»" % stage, **common))
        elif role in AT_POINT_ROLES:
            out.append(_row("at_point", "На точке · %s" % where, goods_id, qty, status="этап «%s»" % stage, **common))
    return out


def _own_rows(conn, goods) -> List[dict]:
    try:
        rows = conn.execute("SELECT m.place_id, p.name, m.goods_id, MAX(m.name), SUM(m.delta) FROM stock_move m JOIN stock_place p ON p.id = m.place_id "
                            "GROUP BY m.place_id, m.goods_id HAVING SUM(m.delta) > 0 ORDER BY p.name, m.goods_id").fetchall()
    except sqlite3.OperationalError:
        return []
    return [_row("own", "Свой склад · %s" % r[1], r[2], int(r[4]), name=r[3] or "", status="остаток по движениям", place_id=r[0],
                 href="/catalog/item/%s" % r[2]) for r in rows if goods is None or r[2] in goods]


def rows(conn, goods: Optional[Iterable[str]] = None, kinds: Optional[Iterable[str]] = None) -> List[dict]:
    """Every place of every position (`goods`: only these; `kinds`: only these places). «Свой склад» only with its module on. Each row is
    completed from the supplier's card (code, name, brand, size, season) where it says less."""
    from . import oth_stock
    goods = None if goods is None else {str(g) for g in goods if g}
    kinds = set(kinds or KINDS)
    test = oth_stock._test_points(conn)
    found: List[dict] = []
    cards = _catalog(conn, goods, live=True) if "supplier" in kinds else {}
    if "supplier" in kinds:
        found += _supplier_rows(conn, cards)
    if "oth" in kinds:
        found += _oth_rows(conn, goods, test)
    if kinds & {"transit", "driver", "at_point"}:
        found += [r for r in _order_rows(conn, goods, test) if r["kind"] in kinds]
    if "own" in kinds and own_on(conn):
        found += _own_rows(conn, goods)
    cards.update(_catalog(conn, {r["goods_id"] for r in found if r["goods_id"] not in cards}))
    for r in found:
        info = cards.get(r["goods_id"]) or {}
        r["code"] = r["code"] or info.get("code", "")
        r["name"] = (info.get("name") or r["name"]) if r["kind"] == "supplier" else (r["name"] or info.get("name", ""))
        r["brand"] = info.get("brand") or r["brand"]
        r["size"] = info.get("size") or size_in(r["name"])
        r["season"] = info.get("season") or r["season"]
        r["season_label"] = SEASONS.get(r["season"], "")
    order = list(KINDS)
    found.sort(key=lambda r: (r["name"].casefold(), r["goods_id"], order.index(r["kind"]), r["place"]))
    return found


@dataclass
class Filters:
    kind: str = ""
    point: Optional[int] = None
    brand: str = ""
    size: str = ""
    season: str = ""
    query: str = ""

    def on(self) -> bool:
        return bool(self.kind or self.point is not None or self.brand or self.size or self.season or self.query)


def narrow(found: List[dict], f: Filters) -> List[dict]:
    brand = f.brand.strip().casefold()
    size = size_key(f.size)
    words = [w for w in f.query.casefold().split() if w]
    out = []
    for r in found:
        if f.kind and r["kind"] != f.kind or f.point is not None and r["point_id"] != f.point:
            continue
        if brand and brand not in r["brand"].casefold() or f.season and r["season"] != f.season:
            continue
        if size and size not in size_key(r["size"] or r["name"]):
            continue
        text = " ".join((r["name"], r["code"], r["goods_id"], r["number"], r["place"])).casefold()
        if words and not all(w in text for w in words):
            continue
        out.append(r)
    return out


def totals(found: List[dict]) -> List[dict]:
    """Per place kind (in the order of KINDS): pieces and positions; the last line is «Всего»."""
    out = []
    for kind, label in KINDS.items():
        part = [r for r in found if r["kind"] == kind]
        if part:
            out.append({"kind": kind, "label": label, "qty": sum(r["qty"] for r in part), "positions": len({r["goods_id"] for r in part})})
    out.append({"kind": "", "label": "Всего", "qty": sum(r["qty"] for r in found), "positions": len({r["goods_id"] for r in found})})
    return out


def where(conn, goods_ids: Iterable[str]) -> Dict[str, List[dict]]:
    """goods_id → its places (the cards «Где лежит» of a position and of an order)."""
    out: Dict[str, List[dict]] = {}
    for r in rows(conn, goods_ids):
        out.setdefault(r["goods_id"], []).append(r)
    return out


# ---- «Свой склад» ----------------------------------------------------------------------------------------------------------------------

def list_places(conn) -> List[dict]:
    return [{"id": r[0], "name": r[1], "active": bool(r[2])} for r in conn.execute("SELECT id, name, active FROM stock_place ORDER BY name, id")]


def _need_on(conn) -> None:
    if not own_on(conn):
        raise StockError("Модуль «Свой склад» выключен: включите его в «Настройки → Модули».")


def add_place(conn, name, now: str, author: str) -> int:
    _need_on(conn)
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= NAME_MAX:
        raise StockError("Название склада: от 1 до %d знаков." % NAME_MAX)
    if any(n.casefold() == name.casefold() for (n,) in conn.execute("SELECT name FROM stock_place")):
        raise StockError("Склад с таким названием уже есть.")
    try:
        place_id = conn.execute("INSERT INTO stock_place (name, kind, created_at, created_by) VALUES (?, 'own', ?, ?)", (name, now, author)).lastrowid
    except sqlite3.IntegrityError:                         # the same name a moment ago (another press)
        conn.rollback()
        raise StockError("Склад с таким названием уже есть.")
    store.write_audit(conn, now, author, "stock_place_added", {"id": place_id, "name": name})
    conn.commit()
    return place_id


def balance(conn, place_id, goods_id) -> int:
    row = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM stock_move WHERE place_id = ? AND goods_id = ?", (int(place_id), str(goods_id))).fetchone()
    return int(row[0])


def find_goods(conn, text) -> Optional[dict]:
    """A position of the catalog by its id or its supplier's code (exactly): {goods_id, name} or None. A code two suppliers share is refused
    (StockError: the Id tells them apart)."""
    text = str(text or "").strip()
    if not text:
        return None
    name = "COALESCE(json_extract(data, '$.name_orig'), json_extract(data, '$.name'), '')"
    row = conn.execute("SELECT goods_id, %s FROM catalog_item WHERE goods_id = ?" % name, (text,)).fetchone()
    if row is None:
        found = conn.execute("SELECT goods_id, %s FROM catalog_item WHERE json_extract(data, '$.code') = ? LIMIT 2" % name, (text,)).fetchall()
        if len(found) > 1:
            raise StockError("Код %s есть у нескольких поставщиков: укажите Id позиции." % text)
        row = found[0] if found else None
    return {"goods_id": row[0], "name": row[1] or ""} if row else None


def _place(conn, place_id) -> dict:
    try:
        wanted = int(place_id)
    except (TypeError, ValueError):
        wanted = None
    found = next((p for p in list_places(conn) if p["id"] == wanted and p["active"]), None)
    if found is None:
        raise StockError("Такого склада нет.")
    return found


def _pieces(value, low: int = 1) -> int:
    try:
        qty = int(str(value or "").strip())
    except ValueError:
        raise StockError("Количество — целое число.")
    if not low <= qty <= MAX_QTY:
        raise StockError("Количество: от %d до %d." % (low, MAX_QTY))
    return qty


def move(conn, kind: str, place_id, goods, qty, now: str, author: str, to_place_id=None, note: str = "") -> int:
    """One move of «Свой склад»: «in» +qty, «out» −qty (not below zero), «move» −qty here and +qty at `to_place_id`, «count» sets the
    balance to `qty` (the difference is written). Under the write lock: two presses never take the same pieces. Returns the change of
    the balance at `place_id`. Nothing but stock_move is written (and the audit)."""
    _need_on(conn)
    if kind not in MOVE_KINDS:
        raise StockError("Неизвестное движение.")
    place = _place(conn, place_id)
    found = find_goods(conn, goods)
    if found is None:
        raise StockError("Позиция не найдена в каталоге: укажите её код или Id.")
    qty = _pieces(qty, 0 if kind == "count" else 1)
    note = " ".join(str(note or "").split())[:NOTE_MAX]
    target = _place(conn, to_place_id) if kind == "move" else None
    if target and target["id"] == place["id"]:
        raise StockError("Перемещение: выберите другой склад.")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        have = balance(conn, place["id"], found["goods_id"])
        delta = {"in": qty, "out": -qty, "move": -qty, "count": qty - have}[kind]
        if have + delta < 0:
            raise StockError("На складе «%s» только %d шт." % (place["name"], have))
        if delta == 0:
            raise StockError("Остаток уже %d шт.: движение не нужно." % have)
        sql = "INSERT INTO stock_move (at, author, kind, place_id, goods_id, name, delta, pair, note) VALUES (?,?,?,?,?,?,?,?,?)"
        first = conn.execute(sql, (now, author, kind, place["id"], found["goods_id"], found["name"], delta, None, note)).lastrowid
        if target:
            conn.execute(sql, (now, author, kind, target["id"], found["goods_id"], found["name"], qty, first, note))
            conn.execute("UPDATE stock_move SET pair = ? WHERE id = ?", (first, first))
        store.write_audit(conn, now, author, "stock_move", {"kind": kind, "place": place["id"], "to": target["id"] if target else None,
                                                            "goods": found["goods_id"], "delta": delta})
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return delta


def moves(conn, limit: int = 50) -> List[dict]:
    rows_ = conn.execute("SELECT m.id, m.at, m.author, m.kind, p.name, m.goods_id, m.name, m.delta, m.pair, m.note FROM stock_move m "
                         "JOIN stock_place p ON p.id = m.place_id ORDER BY m.id DESC LIMIT ?", (int(limit),)).fetchall()
    return [{"id": r[0], "at": r[1], "author": r[2], "kind": r[3], "kind_label": MOVE_KINDS.get(r[3], r[3]), "place": r[4], "goods_id": r[5],
             "name": r[6], "delta": r[7], "pair": r[8], "note": r[9]} for r in rows_]

