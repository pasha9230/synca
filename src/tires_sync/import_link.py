"""The rows of a checked import (finance_verified_row, «Раздел прибыли» → «Импорт») tied to the orders of the panel, so an order counted in
the import is not counted a second time after it (the owner 2026-12-24, plans/2026-12-24-money-bugs-prompt.md §1).

Why: the import is built by the day of the ORDER («Дата счета»), the panel counts by the day the tyres were GIVEN («Выполнено», the owner
24.12: the panel counts right). An order of 26.11 given on 28.11 lies in both: the import (its day) and the panel's sales of 28.11. The rows
of the import hold no number of an order, so the order is found by its day of the invoice (calc_terms.order_day), the size, the pieces and
the sum (of the sale or of MIM). One order for one row: tied by itself. Two or more that fit, or one order that fits two rows: «Требует
решения» — the owner chooses (`choose`), the panel never guesses. A choice is kept (table finance_import_link), the journal has it, it can be
undone (`unchoose`).

What a tie does (`repeats`, the one rule of every money count but «Касса»): after the last day of its import
- a row «Продано»: the order's sales are not counted again (the profit, the tyres, the revenue of «Раздел прибыли», the Dashboard, «Отчёт
  за период», «Юнит-экономика») and the point is not paid for it again;
- another row with tyres the point is paid for («платим точке» > 0, e.g. «Невыкуп» paid at the point): the point is not paid again; a later
  sale of those tyres (sold from «На ОТХ») is a sale of its own and counts.
«Финансы → Деньги» («Касса») is never touched: the money of such an order came after the import (finance_dds keeps counting it)."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from . import store

SOLD = "Продано"
TOL = 1.0                                # ₽: the sum of the file and of the panel may differ by rounding


def _size(text) -> str:
    """«205/55 R16», «205/55R16 94V», «Nokian 205/55 R16» → «2055516» (width, profile, R); "" when none."""
    m = re.search(r"(\d{3})\s*/\s*(\d{2})\s*Z?R?\s*-?\s*(\d{2}(?:[.,]5)?)", str(text or ""), re.I)
    return "%s%s%s" % (m.group(1), m.group(2), m.group(3).replace(",", ".")) if m else ""


def _rows(conn) -> List[dict]:
    names = ("id", "batch_id", "end", "day", "brand", "size", "model", "qty", "sum_mim", "sum_sale", "result", "pay_qty", "point", "line")
    try:
        return [dict(zip(names, r)) for r in conn.execute(
            "SELECT v.id, v.batch_id, i.end_day, v.day, v.brand, v.size, v.model, v.qty, v.sum_mim, v.sum_sale, v.result, v.pay_qty, v.point, "
            "v.line FROM finance_verified_row v JOIN finance_import i ON i.id = v.batch_id WHERE i.deleted_at = '' ORDER BY v.batch_id, v.line")]
    except Exception:                                    # noqa: BLE001 - a base without the import: nothing to tie
        return []


def _orders(conn, days: set) -> Dict[str, List[dict]]:
    """day of the invoice → [{id, label, items: [{size, qty, sale, mim}]}] of the orders whose day (calc_terms.order_day) is one of `days`."""
    from . import calc_terms
    if not days:
        return {}
    lo, hi = min(days), max(days)
    out: Dict[str, List[dict]] = {}
    # only the orders a repeat can be about: a sale or an arrival of the point after the first day of the imports
    ids = {int(m) for (m,) in conn.execute("SELECT DISTINCT CAST(substr(note, 8) AS INTEGER) FROM sale WHERE source = 'order' AND note LIKE "
                                           "'Заказ №%' AND reversed_at IS NULL AND day > ?", (lo,))}
    ids |= {int(r[0]) for r in conn.execute("SELECT DISTINCT order_id FROM order_arrival")}
    cards = [r for r in conn.execute("SELECT id, created_at, webmim_id, webmim_number FROM order_card WHERE substr(created_at, 1, 10) <= ? "
                                     "AND substr(created_at, 1, 10) >= date(?, '-60 day')", (hi, lo)).fetchall() if int(r[0]) in ids]
    for cid, created, wid, wnum in cards:
        day = calc_terms.order_day(conn, {"id": cid, "created_at": created, "webmim_id": wid, "webmim_number": wnum})
        if day not in days:
            continue
        items = [{"size": _size(name), "qty": int(qty or 0), "sale": float(sale or 0) * int(qty or 0), "mim": float(mim or 0) * int(qty or 0)}
                 for name, qty, sale, mim in conn.execute("SELECT name, qty, sale_unit, supplier_price FROM order_item WHERE order_id = ?", (cid,))]
        out.setdefault(day, []).append({"id": int(cid), "label": str(wnum or cid), "items": [i for i in items if i["qty"] > 0]})
    return out


def _fits(row: dict, order: dict) -> bool:
    size = _size(row["size"]) or _size(row["model"])
    if not size:
        return False
    mine = [i for i in order["items"] if i["size"] == size]
    if not mine or sum(i["qty"] for i in mine) != int(row["qty"] or 0):
        return False
    sale, mim = sum(i["sale"] for i in mine), sum(i["mim"] for i in mine)
    return abs(sale - float(row["sum_sale"] or 0)) <= TOL or abs(mim - float(row["sum_mim"] or 0)) <= TOL


def _chosen(conn) -> Dict[int, Optional[int]]:
    """row → the order the owner chose (None: «нет такого заказа в панели»)."""
    try:
        return {int(r[0]): (int(r[1]) if r[1] is not None else None)
                for r in conn.execute("SELECT row_id, order_id FROM finance_import_link WHERE undone_at = ''")}
    except Exception:                                    # noqa: BLE001 - before the migration
        return {}


def links(conn) -> dict:
    """{"tied": {row id: order id}, "open": [{"row", "candidates": [{id, label}]}] («Требует решения»)}. A row the owner chose keeps the
    choice; a row with exactly one order that fits and that no other row fits too is tied by itself; a row no order fits is not tied."""
    rows = _rows(conn)
    chosen = _chosen(conn)
    by_day = _orders(conn, {r["day"] for r in rows if r["day"]})
    fits: Dict[int, List[dict]] = {}
    for r in rows:
        if r["id"] in chosen:
            continue
        found = [o for o in by_day.get(r["day"], []) if _fits(r, o)]
        if found:
            fits[r["id"]] = found
    taken = {o for o in chosen.values() if o is not None}
    claims: Dict[int, int] = {}
    for found in fits.values():
        for o in found:
            claims[o["id"]] = claims.get(o["id"], 0) + 1
    tied = {rid: oid for rid, oid in chosen.items() if oid is not None}
    open_rows = []
    by_id = {r["id"]: r for r in rows}
    for rid, found in fits.items():
        free = [o for o in found if o["id"] not in taken]
        if len(free) == 1 and claims[free[0]["id"]] == 1:
            tied[rid] = free[0]["id"]
        elif free:
            open_rows.append({"row": by_id[rid], "candidates": [{"id": o["id"], "label": o["label"]} for o in free]})
    return {"tied": tied, "open": open_rows, "rows": by_id}


def repeats(conn) -> dict:
    """{"sales": {order: the last day of its import} — its sales after that day are counted already by the import (a row «Продано»);
    "fees": {order: the day} — the point was paid for its tyres in the import (a row «Продано» or «платим точке» > 0)}."""
    got = links(conn)
    sales: Dict[int, str] = {}
    fees: Dict[int, str] = {}
    for rid, oid in got["tied"].items():
        r = got["rows"].get(rid)
        if r is None:
            continue
        if r["result"] == SOLD:
            sales[oid] = max(sales.get(oid, ""), r["end"])
        if r["result"] == SOLD or int(r["pay_qty"] or 0) > 0:
            fees[oid] = max(fees.get(oid, ""), r["end"])
    return {"sales": sales, "fees": fees}


def order_of_note(note) -> Optional[int]:
    m = re.match(r"^Заказ №(\d+)$", str(note or ""))
    return int(m.group(1)) if m else None


def drop_sales(conn, rows: List[dict], found: Optional[dict] = None) -> List[dict]:
    """The sale rows less those the import counted already (`repeats`: an order's sale after the last day of its import)."""
    found = found if found is not None else repeats(conn)
    after = found["sales"]
    if not after:
        return rows
    out = []
    for r in rows:
        oid = order_of_note(r.get("note")) if r.get("source") == "order" else None
        if oid is not None and oid in after and str(r["day"]) > after[oid]:
            continue
        out.append(r)
    return out


def fee_repeat(found: dict, order_id: Optional[int], day: str) -> bool:
    """The point's fee of this order on this day was paid in the import already."""
    return order_id is not None and order_id in found["fees"] and str(day) > found["fees"][order_id]


# ---- «Требует решения»: the owner's choice ------------------------------------------------------------------------------------------------

def choose(conn, row_id, order_id, now: str, author: str) -> None:
    """The row is this order (order_id None / "": there is no such order in the panel). Replaces an earlier choice (kept, undone)."""
    rid = int(row_id)
    got = links(conn)
    if rid not in got["rows"]:
        raise ValueError("Такой строки импорта нет: обновите страницу.")
    oid = int(order_id) if str(order_id or "").strip().isdigit() else None
    if oid is not None and not conn.execute("SELECT 1 FROM order_card WHERE id = ?", (oid,)).fetchone():
        raise ValueError("Такого заказа нет.")
    with conn:
        conn.execute("UPDATE finance_import_link SET undone_at = ?, undone_by = ? WHERE row_id = ? AND undone_at = ''", (now, author, rid))
        conn.execute("INSERT INTO finance_import_link (row_id, order_id, at, by) VALUES (?,?,?,?)", (rid, oid, now, author))
    r = got["rows"][rid]
    store.write_audit(conn, now, author, "finance_import_link", {"row": rid, "line": r["line"], "day": r["day"], "size": r["size"],
                                                                "order": oid, "было": got["tied"].get(rid)})


def unchoose(conn, row_id, now: str, author: str) -> None:
    """«Отменить» the owner's choice: the row is tied by the rule again (or waits in «Требует решения»)."""
    with conn:
        changed = conn.execute("UPDATE finance_import_link SET undone_at = ?, undone_by = ? WHERE row_id = ? AND undone_at = ''",
                               (now, author, int(row_id))).rowcount
    if not changed:
        raise ValueError("Выбора по этой строке нет.")
    store.write_audit(conn, now, author, "finance_import_link_undo", {"row": int(row_id)})


def overview(conn) -> dict:
    """The page: {"tied": [{row, order, label, sold, fee, how}], "open": as links}."""
    got = links(conn)
    chosen = _chosen(conn)
    labels = {r[0]: str(r[1] or r[0]) for r in conn.execute("SELECT id, webmim_number FROM order_card")}
    tied = []
    for rid, oid in sorted(got["tied"].items(), key=lambda kv: (got["rows"][kv[0]]["day"], kv[0])):
        r = got["rows"][rid]
        tied.append({"row": r, "order": oid, "label": labels.get(oid, str(oid)), "sold": r["result"] == SOLD,
                     "fee": r["result"] == SOLD or int(r["pay_qty"] or 0) > 0, "how": "выбрано вручную" if rid in chosen else "само"})
    none = [got["rows"][rid] for rid, oid in chosen.items() if oid is None and rid in got["rows"]]
    return {"tied": tied, "open": got["open"], "none": none}
