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
    """The key of a size: a tyre «205/55 R16», «205/55R16 94V», «205/55/16» (the import and the names of WebMIM, 2026-12-24) → «2055516»;
    a disc (no tyre size: «R16» of the import, «6,5\\R16 5*139,7» of a name) → «R16»; "" when none."""
    text = str(text or "")
    m = re.search(r"(\d{3})\s*/\s*(\d{2})\s*(?:/|Z?R)?\s*-?\s*(\d{2}(?:[.,]5)?)(?!\d)", text, re.I)
    if m:
        return "%s%s%s" % (m.group(1), m.group(2), m.group(3).replace(",", "."))
    d = re.search(r"(?:^|[\s\\/])R\s?(\d{2})\b", text, re.I)
    return "R%s" % d.group(1) if d else ""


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
    lo = min(days)
    out: Dict[str, List[dict]] = {}
    # only the orders a repeat can be about: a sale or an arrival of the point after the first day of the imports
    ids = {int(m) for (m,) in conn.execute("SELECT DISTINCT CAST(substr(note, 8) AS INTEGER) FROM sale WHERE source = 'order' AND note LIKE "
                                           "'Заказ №%' AND reversed_at IS NULL AND day > ?", (lo,))}
    ids |= {int(r[0]) for r in conn.execute("SELECT DISTINCT order_id FROM order_arrival")}
    cards = [r for r in conn.execute("SELECT id, created_at, webmim_id, webmim_number FROM order_card WHERE substr(created_at, 1, 10) >= "
                                     "date(?, '-60 day')", (lo,)).fetchall() if int(r[0]) in ids]      # the day of the invoice decides
    for cid, created, wid, wnum in cards:
        day = calc_terms.order_day(conn, {"id": cid, "created_at": created, "webmim_id": wid, "webmim_number": wnum})
        if day not in days:
            continue
        items = [{"size": _size(name), "qty": int(qty or 0), "sale": float(sale or 0) * int(qty or 0), "mim": float(mim or 0) * int(qty or 0)}
                 for name, qty, sale, mim in conn.execute("SELECT name, qty, sale_unit, supplier_price FROM order_item WHERE order_id = ?", (cid,))]
        out.setdefault(day, []).append({"id": int(cid), "label": str(wnum or cid), "items": [i for i in items if i["qty"] > 0]})
    return out


def _row_size(row: dict) -> str:
    return _size(row["size"]) or _size(row["model"])


def _sum_fits(rows: List[dict], order: dict, size: str) -> bool:
    """The rows (one day, one size) are the order's tyres of that size: the same pieces and the sum of the sale or of MIM (±TOL)."""
    mine = [i for i in order["items"] if i["size"] == size]
    if not mine or sum(i["qty"] for i in mine) != sum(int(r["qty"] or 0) for r in rows):
        return False
    sale, mim = sum(i["sale"] for i in mine), sum(i["mim"] for i in mine)
    return (abs(sale - sum(float(r["sum_sale"] or 0) for r in rows)) <= TOL
            or abs(mim - sum(float(r["sum_mim"] or 0) for r in rows)) <= TOL)


def _chosen(conn) -> Dict[int, Optional[int]]:
    """row → the order the owner chose (None: «нет такого заказа в панели»)."""
    try:
        return {int(r[0]): (int(r[1]) if r[1] is not None else None)
                for r in conn.execute("SELECT row_id, order_id FROM finance_import_link WHERE undone_at = ''")}
    except Exception:                                    # noqa: BLE001 - before the migration
        return {}


def links(conn) -> dict:
    """{"tied": {row id: order id}, "open": [{"row", "candidates": [{id, label}], "near": bool}] («Требует решения»), "rows"}.
    One order may hold several rows: one per size, or the rows of one day and size that together are its tyres of that size (e.g. 2
    «Продано» + 2 «Невыкуп»). A choice of the owner is kept. A group of rows (a day, a size) is tied by itself when exactly one order has
    that size that day with the same pieces and sum, and no other group of that day and size claims it. Else, when orders of that day have
    that size (the pieces or the sum differ, or two fit): «Требует решения» — never guessed. No order of that day has the size: not tied."""
    rows = _rows(conn)
    chosen = _chosen(conn)
    by_id = {r["id"]: r for r in rows}
    by_day = _orders(conn, {r["day"] for r in rows if r["day"]})
    tied = {rid: oid for rid, oid in chosen.items() if oid is not None and rid in by_id}
    taken = {(oid, _row_size(by_id[rid])) for rid, oid in tied.items()}
    groups: Dict[tuple, List[dict]] = {}
    for r in rows:
        size = _row_size(r)
        if r["id"] in chosen or not size or not r["day"]:
            continue
        groups.setdefault((r["batch_id"], r["day"], size), []).append(r)
    plans = []
    claims: Dict[tuple, int] = {}
    for (_b, day, size), group in groups.items():
        have = [o for o in by_day.get(day, []) if any(i["size"] == size for i in o["items"]) and (o["id"], size) not in taken]
        fit = [o for o in have if _sum_fits(group, o, size)]
        if not fit and len(group) > 1:
            # two orders of one size that day, one row each (e.g. 4 шт за 25 800 and 4 шт за 22 800 — the live base 2026-12-24): each row
            # fits exactly one order and no two rows the same one — tied row by row
            singles = [[o for o in have if _sum_fits([r], o, size)] for r in group]
            if all(len(x) == 1 for x in singles) and len({x[0]["id"] for x in singles}) == len(group):
                for r, x in zip(group, singles):
                    tied[r["id"]] = x[0]["id"]
                    taken.add((x[0]["id"], size))
                continue
        if not fit:
            fit = [o for o in have if any(_sum_fits([r], o, size) for r in group)]   # one row of the group is the whole order
        plans.append((group, size, have, fit))
        for o in fit:
            claims[(o["id"], size)] = claims.get((o["id"], size), 0) + 1
    open_rows = []
    for group, size, have, fit in plans:
        if len(fit) == 1 and claims[(fit[0]["id"], size)] == 1:
            whole = _sum_fits(group, fit[0], size)
            for r in group:
                if whole or _sum_fits([r], fit[0], size):
                    tied[r["id"]] = fit[0]["id"]
                elif have:
                    open_rows.append({"row": r, "candidates": [{"id": o["id"], "label": o["label"]} for o in have], "near": True})
            continue
        for r in group:
            if have:
                open_rows.append({"row": r, "candidates": [{"id": o["id"], "label": o["label"]} for o in (fit or have)], "near": not fit})
    open_rows.sort(key=lambda o: (o["row"]["day"], o["row"]["line"]))
    return {"tied": tied, "open": open_rows, "rows": by_id}


def repeats(conn) -> dict:
    """`_repeats`, counted once per request of the panel (common.once; outside a request: afresh)."""
    try:
        from .panel.common import once
    except Exception:                                    # noqa: BLE001 - no panel (a command): afresh
        return _repeats(conn)
    return once(("import_link.repeats", id(conn)), lambda: _repeats(conn))


def _repeats(conn) -> dict:
    """{"sales": {order: {size: the last day of its import}} — the order's sales of that size after that day are counted by the import
    already (every row of the order and size is «Продано»; a mix of «Продано» and another result: the sale is not left out, the rows wait
    in «Требует решения» as «почти»); "fees": {order: the day} — the point was paid for the order's tyres in the import (a row «Продано» or
    «платим точке» > 0); the order of storage of a cancelled order (oth_storage) shares its fee mark; "taken": {order: (pieces, the day)}
    — the tyres an order took from «На ОТХ» of such an order (order_item_oth): its issue of them is not paid again}."""
    got = links(conn)
    by_size: Dict[tuple, List[dict]] = {}
    fees: Dict[int, str] = {}
    for rid, oid in got["tied"].items():
        r = got["rows"].get(rid)
        if r is None:
            continue
        by_size.setdefault((oid, _row_size(r)), []).append(r)
        if r["result"] == SOLD or int(r["pay_qty"] or 0) > 0:
            fees[oid] = max(fees.get(oid, ""), r["end"])
    sales: Dict[int, Dict[str, str]] = {}
    for (oid, size), found in by_size.items():
        if size and all(r["result"] == SOLD for r in found):
            sales.setdefault(oid, {})[size] = max(r["end"] for r in found)
    try:
        from . import oth_storage
        for rec in oth_storage.record_ids(conn):
            src = oth_storage.source_of(conn, rec)
            if src in fees and rec not in fees:
                fees[int(rec)] = fees[src]
    except Exception:                                    # noqa: BLE001 - no records of storage
        pass
    taken: Dict[int, tuple] = {}
    if fees:
        ids = sorted(fees)
        for at in range(0, len(ids), 500):
            part = ids[at:at + 500]
            for order_id, src, qty in conn.execute("SELECT order_id, from_order, SUM(qty) FROM order_item_oth WHERE undone_at = '' AND from_order IN (%s) "
                                                   "GROUP BY order_id, from_order" % ",".join("?" * len(part)), part):
                was = taken.get(int(order_id), (0, ""))
                taken[int(order_id)] = (was[0] + int(qty or 0), max(was[1], fees[int(src)]))
    return {"sales": sales, "fees": fees, "taken": taken}


def order_of_note(note) -> Optional[int]:
    m = re.match(r"^Заказ №(\d+)$", str(note or ""))
    return int(m.group(1)) if m else None


def drop_sales(conn, rows: List[dict], found: Optional[dict] = None) -> List[dict]:
    """The sale rows less those the import counted already (`repeats`: a sale of the order's size sold in the import, after its last day);
    the order's other tyres (another size) count."""
    found = found if found is not None else repeats(conn)
    after = found["sales"]
    if not after:
        return rows
    out = []
    for r in rows:
        oid = order_of_note(r.get("note")) if r.get("source") == "order" else None
        sizes = after.get(oid) if oid is not None else None
        end = sizes.get(_size(r.get("name"))) if sizes else None
        if end is not None and str(r["day"]) > end:
            continue
        out.append(r)
    return out


def taken_repeat(found: dict, order_id: Optional[int], day: str) -> int:
    """The tyres of this order's sale taken from «На ОТХ» of an order the import paid the point for already."""
    got = found.get("taken", {}).get(order_id) if order_id is not None else None
    return got[0] if got and str(day) > got[1] else 0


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
