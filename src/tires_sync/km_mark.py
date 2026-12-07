"""«Отметить списание КМ» of «Заказы → Ещё» (the owner 2026-12-07): the marking codes of the tyres the supplier wrote off, many orders at
once. The person pastes the numbers of the orders in MIM (`order_card.webmim_number`), sees «было → станет» and confirms; every order of a
number with an empty «Коды маркировки списаны» (`codes_written_off_at`) gets today's date and a record of its journal. The record is what
sends the row to the Google sheet again (order_sheet._due), where «Списание» follows the field. A mark already there is kept with its date;
the mark is never taken off here (the window of the order does that, one by one). No new table: the field and the journal are there."""
from __future__ import annotations

import json
import re
from typing import Dict, List

from .orders import OrderError, add_event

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


def _orders_of(conn, numbers: List[str]) -> Dict[str, list]:
    """Every order of each number: the client's order «N О» (its row is the row of the Google sheet) and the record of storage «N» of its
    tyres on «На ОТХ» both, so the row of the sheet gets the mark too (order_sheet.common_of reads the client's order)."""
    found: Dict[str, list] = {n: [] for n in numbers}
    if not numbers:
        return found
    rows = conn.execute(
        "SELECT c.id, c.webmim_number, c.client_name, c.client_phone, c.codes_written_off_at, COALESCE(s.name, '') AS stage,"
        " COALESCE(p.name, '') AS point FROM order_card c LEFT JOIN order_stage s ON s.id = c.stage_id LEFT JOIN point p ON p.id = c.point_id"
        " WHERE TRIM(c.webmim_number) != '' ORDER BY c.id").fetchall()
    for row in rows:
        number = _digits(row[1])
        if number not in found:
            continue
        items = [r[0] for r in conn.execute("SELECT name FROM order_item WHERE order_id = ? ORDER BY id", (row[0],))]
        found[number].append({"id": row[0], "number": row[1].strip(), "client": _short(row[2], row[3]), "items": items,
                              "marked": row[4], "stage": row[5], "point": row[6]})
    return found


def _short(name: str, phone: str) -> str:
    name = (name or "").strip()
    if name:
        return name.split()[0][:30]
    digits = re.sub(r"\D", "", phone or "")
    return "…" + digits[-4:] if digits else "—"


def preview(conn, text: str) -> dict:
    """«было → станет»: `mark` — the orders that get the date, `kept` — marked before (their date stays), `missing` — numbers with no order."""
    numbers = parse_numbers(text)
    found = _orders_of(conn, numbers)
    mark, kept, missing = [], [], []
    for number in numbers:
        if not found[number]:
            missing.append(number)
        for order in found[number]:
            (kept if order["marked"] else mark).append(order)
    return {"numbers": numbers, "mark": mark, "kept": kept, "missing": missing}


def apply(conn, order_ids: List[int], day: str, now: str, author: str) -> dict:
    """The orders the preview offered get `day` where the mark is still empty (a second press, or a mark set meanwhile, changes nothing)."""
    ids = sorted({int(i) for i in order_ids})
    if not ids:
        raise OrderError("Отмечать нечего: в списке нет заказов без отметки.")
    marked = []
    for card_id in ids:
        cur = conn.execute("UPDATE order_card SET codes_written_off_at = ?, updated_at = ? WHERE id = ? AND codes_written_off_at = ''",
                           (day, now, card_id))
        if cur.rowcount == 1:
            add_event(conn, card_id, now, author, "field", EVENT)
            marked.append(card_id)
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (now, author, ACTION, json.dumps({"marked": len(marked), "skipped": len(ids) - len(marked), "orders": marked[:200]})))
    conn.commit()
    return {"marked": len(marked), "skipped": len(ids) - len(marked)}
