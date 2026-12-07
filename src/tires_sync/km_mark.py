"""«Отметить списание КМ» of «Заказы → Ещё» (the owner 2026-12-07): the marking codes of the tyres the supplier wrote off, many orders at
once. The person pastes the numbers of the orders in MIM (`order_card.webmim_number`), sees «было → станет» and confirms; every order of a
number with an empty «Коды маркировки списаны» (`codes_written_off_at`) gets today's date and a record of its journal. The record is what
sends the row to the Google sheet again (order_sheet._due), where «Списание» follows the field. Only the orders whose tyres are sold get it
(markable: «Выполнено» / «Отправлен в ТК», never a record of storage of «На ОТХ»); a sale by the point from «На ОТХ» marks the client's
order whose row of the sheet shows it (sheet_rows). A mark already there is kept with its date;
the mark is never taken off here (the window of the order does that, one by one). No new table: the field and the journal are there."""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional

from . import oth_point_sale, oth_storage
from .orders import SHIPPED, OrderError, add_event

ACTION = "orders_km_mark"
EVENT = "Списание кодов маркировки отмечено (массово)"
MAX_NUMBERS = 500
_SPLIT = re.compile(r"[\s,;]+")


def _digits(number) -> str:
    """The number compared by its digits, as the search of the board (orders.board_matches): «№ 5001», «5001 О» (the client's order the
    tyres of «На ОТХ» left, oth_storage.LETTER) and «5001» of the record of storage are one number of MIM."""
    return re.sub(r"\D", "", str(number or ""))


def parse_numbers(text: str) -> List[str]:
    """The numbers pasted: one a line, or through commas / semicolons / spaces; only the digits count («№», a letter «О» after a space
    are dropped); each once, in order."""
    seen, out = set(), []
    for part in _SPLIT.split(text or ""):
        number = _digits(part)
        if number and number not in seen:
            seen.add(number)
            out.append(number)
    if len(out) > MAX_NUMBERS:
        raise OrderError("Слишком много номеров: %d. За один раз — не больше %d." % (len(out), MAX_NUMBERS))
    return out


WON = ("done", SHIPPED)                 # «Выполнено», «Отправлен в ТК»: the roles of the stages whose tyres are sold (the owner 2026-12-07)
_FIELDS = ("SELECT c.id, c.webmim_number, c.client_name, c.client_phone, c.codes_written_off_at, COALESCE(s.name, '') AS stage,"
           " COALESCE(p.name, '') AS point, COALESCE(s.code, '') AS code FROM order_card c LEFT JOIN order_stage s ON s.id = c.stage_id"
           " LEFT JOIN point p ON p.id = c.point_id")


def _order(conn, row, records: set) -> dict:
    items = [r[0] for r in conn.execute("SELECT name FROM order_item WHERE order_id = ? ORDER BY id", (row[0],))]
    return {"id": row[0], "number": (row[1] or "").strip(), "client": _short(row[2], row[3]), "items": items, "marked": row[4],
            "stage": row[5], "point": row[6], "code": row[7], "record": row[0] in records, "row_of": None}


def _orders_of(conn, numbers: List[str]) -> Dict[str, list]:
    """Every order of each number, whatever its stage: the client's order «N О», the record of storage «N» of its tyres, the order that
    bought them; preview decides which of them gets the mark."""
    found: Dict[str, list] = {n: [] for n in numbers}
    if not numbers:
        return found
    records = oth_storage.record_ids(conn)
    for row in conn.execute(_FIELDS + " WHERE TRIM(c.webmim_number) != '' ORDER BY c.id").fetchall():
        number = _digits(row[1])
        if number in found:
            found[number].append(_order(conn, row, records))
    return found


def markable(order: dict) -> bool:
    """The fix of 2026-12-07 (115 numbers gave 119 orders): only an order whose tyres are sold — its stage of the role «Выполнено» or
    «Отправлен в ТК» — and never a record of storage (its tyres lie at the point or went to another order)."""
    return order["code"] in WON and not order["record"]


def _point_sold(conn) -> Dict[int, int]:
    """B → A: the order B the point sold from the record of A's tyres (oth_point_sale.SOLD_OF)."""
    out: Dict[int, int] = {}
    for key, value in conn.execute("SELECT key, value FROM app_state WHERE key LIKE 'oth_point_sold:%'"):
        try:
            sales = json.loads(value) or []
            a = int(key.rsplit(":", 1)[1])
        except (TypeError, ValueError):
            continue
        for sale in sales if isinstance(sales, list) else []:
            if isinstance(sale, dict) and sale.get("order"):
                out[int(sale["order"])] = a
    return out


def sheet_rows(conn, ids) -> Dict[int, int]:
    """B → A: the sale B has no row of its own in the Google sheet, its row is the client's order A's. That is the sale by the point from
    «На ОТХ» (oth_point_sale: «The Google table gets no row of B»), and A's row says «Выполнено» only once every tyre of A is sold
    (order_sheet.common_of): only then A gets the mark too. «Взять с ОТХ» and «Новый клиент» make an order with its own row: no A."""
    sold = _point_sold(conn)
    out: Dict[int, int] = {}
    for b in ids:
        a = sold.get(int(b))
        if a and conn.execute("SELECT 1 FROM order_card WHERE id = ?", (a,)).fetchone() and oth_point_sale.all_sold(conn, a):
            out[int(b)] = a
    return out


def _plan(conn, found: List[dict]) -> dict:
    """mark / kept / skip of the orders found, the rows of the sheet of the sales from «На ОТХ» moved from skip to mark (or kept)."""
    seen = {o["id"]: o for o in found}
    rows = sheet_rows(conn, [o["id"] for o in found if markable(o)])
    records = None
    for b, a in rows.items():
        if a not in seen:
            records = records if records is not None else oth_storage.record_ids(conn)
            row = conn.execute(_FIELDS + " WHERE c.id = ?", (a,)).fetchone()
            seen[a] = _order(conn, row, records)
            found.append(seen[a])
        seen[a]["row_of"] = b
    mark, kept, skip = [], [], []
    for order in found:
        if markable(order) or order["row_of"]:
            (kept if order["marked"] else mark).append(order)
        else:
            skip.append(order)
    stages: Dict[str, int] = {}
    for order in found:
        stages[order["stage"] or "—"] = stages.get(order["stage"] or "—", 0) + 1
    return {"mark": mark, "kept": kept, "skip": skip, "stages": sorted(stages.items(), key=lambda kv: (-kv[1], kv[0]))}


def _short(name: str, phone: str) -> str:
    name = (name or "").strip()
    if name:
        return name.split()[0][:30]
    digits = re.sub(r"\D", "", phone or "")
    return "…" + digits[-4:] if digits else "—"


def preview(conn, text: str) -> dict:
    """«было → станет»: `mark` — the orders that get the date, `kept` — marked before (their date stays), `skip` — found but not marked
    (their stage, a record of storage), `missing` — numbers with no order; `stages` — every order found by its stage."""
    numbers = parse_numbers(text)
    found = _orders_of(conn, numbers)
    plan = _plan(conn, [o for n in numbers for o in found[n]])
    return dict(plan, numbers=numbers, missing=[n for n in numbers if not found[n]])


def preview_ids(conn, ids) -> dict:
    """The same «было → станет» of the orders ticked in «Списание КМ → К списанию» (km_queue)."""
    want = sorted({int(i) for i in ids})
    records = oth_storage.record_ids(conn)
    found = [_order(conn, row, records) for row in (conn.execute(_FIELDS + " WHERE c.id = ?", (i,)).fetchone() for i in want) if row]
    return dict(_plan(conn, found), numbers=[], missing=[])


def apply(conn, order_ids: List[int], day: str, now: str, author: str, event: str = EVENT, commit: bool = True,
          out: Optional[List[int]] = None) -> dict:
    """The orders the preview offered get `day` where the mark is still empty (a second press, or a mark set meanwhile, changes nothing).
    «Отправил» of a file of «Списание КМ» (km_files) passes its own `event`, `commit=False` (its record of the file goes in the same
    transaction) and `out`: the ids it marked, the only ones «Отменить отправку» may take the mark off."""
    ids = sorted({int(i) for i in order_ids})
    if not ids:
        raise OrderError("Отмечать нечего: в списке нет заказов без отметки.")
    plan = preview_ids(conn, ids)
    allowed = {o["id"] for o in plan["mark"]}                         # the rule of the preview again: a form sent by hand marks nothing else
    marked = []
    for card_id in (i for i in ids if i in allowed):
        cur = conn.execute("UPDATE order_card SET codes_written_off_at = ?, updated_at = ? WHERE id = ? AND codes_written_off_at = ''",
                           (day, now, card_id))
        if cur.rowcount == 1:
            add_event(conn, card_id, now, author, "field", event)
            marked.append(card_id)
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (now, author, ACTION, json.dumps({"marked": len(marked), "skipped": len(ids) - len(marked), "orders": marked[:200]})))
    if out is not None:
        out.extend(marked)
    if commit:
        conn.commit()
    unsold = len({o["id"] for o in plan["skip"]} & set(ids))
    return {"marked": len(marked), "skipped": len(ids) - len(marked), "kept": len(ids) - len(marked) - unsold, "unsold": unsold}
