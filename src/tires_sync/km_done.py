"""«Заказы → Списание КМ → Списано» (the owner 2026-12-08): every order with the mark «Списание» (codes_written_off_at), how it got it and
who put it, read from the order's journal (one query for all orders, never one a row):
- «Массово по списку» — km_mark.EVENT: «Заказы → Ещё → Отметить списание КМ» (#202) or «Отметить списание выбранных» of «К списанию»;
- «Файл №N «Отправил»» — km_files.SENT_EVENT, the file found by the record its sending kept (km_file.marked: [order, day, event]);
- «Вручную в карточке» — the field of the card («Списание кодов маркировки: ДАТА», orders.update_card);
- «До раздела» — no record of the mark in the journal (set before the journal knew it, or by the import).
«Снять отметку» (one or many, the owner and the partner): «было → станет», a reason always, a record in the order's journal (that record
sends the row to the Google sheet again, where «Списание» follows the field). The order goes back to «К списанию» when it is of its period.
«История»: the marks of «Массово по списку» and the marks taken off here, grouped by the press (the same time and author)."""
from __future__ import annotations

import io
import json
import re
from datetime import date
from typing import Dict, List, Optional

from . import km_files, km_mark, km_queue, orders
from .orders import OrderError, add_event

BULK, FILE, CARD, BEFORE = "bulk", "file", "card", "before"
METHODS = {BULK: "Массово по списку", FILE: "Файл «Отправил»", CARD: "Вручную в карточке", BEFORE: "До раздела"}
CARD_PREFIX = orders.MARKS["codes_written_off_at"] + ": "             # the card's record: «Списание кодов маркировки: 2026-12-05»
SENT_PREFIX = km_files.SENT_EVENT.split("«")[0]
UNMARK_EVENT = "Отметка списания кодов маркировки снята вручную: %s"     # apart from km_files.UNSENT_EVENT («снята: отменена отправка…»)
UNMARK_PREFIX = UNMARK_EVENT.split("%")[0]
ACTION_UNMARK = "orders_km_unmark"
REASON_MAX = 200
MAX_IDS = 1000


def _is_set(text: str) -> Optional[str]:
    """The way a record of the journal set the mark; None — it is no setting (taken off, «(пусто)», an undo)."""
    if text == km_mark.EVENT:
        return BULK
    if text.startswith(SENT_PREFIX):
        return FILE
    if text.startswith(CARD_PREFIX) and re.match(r"\d{4}-\d{2}-\d{2}", text[len(CARD_PREFIX):]):
        return CARD
    return None


def _sent_events(conn) -> Dict[int, int]:
    """event id → the file whose «Отправил» wrote it (the files sent now; a mark passed to another file at an undo goes with it)."""
    out: Dict[int, int] = {}
    for file_id, marked in conn.execute("SELECT id, marked FROM km_file WHERE status = ?", (km_files.SENT,)):
        try:
            for pair in json.loads(marked or "[]"):
                out[int(pair[2])] = file_id
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _last_marks(conn) -> Dict[int, tuple]:
    """order → (event id, at, author, text) of the last record of the mark in its journal (set or taken off)."""
    out: Dict[int, tuple] = {}
    for order_id, event_id, at, author, text in conn.execute(
            "SELECT order_id, id, at, author, text FROM order_event WHERE kind = 'field' AND text LIKE ? ORDER BY id", (km_files.MARK_WORDS,)):
        out[order_id] = (event_id, at, author, text)
    return out


def written(conn, today: date) -> List[dict]:
    """«Списано»: the marked orders, the newest mark first; each {id, number, point, items, pieces, day, method, how, file_id, who}."""
    marks = {r[0]: r[1] for r in conn.execute("SELECT id, codes_written_off_at FROM order_card WHERE codes_written_off_at != ''")}
    lines = km_queue._lines(conn, sorted(marks), today)
    events, files, nos = _last_marks(conn), _sent_events(conn), km_files.numbers(conn)
    edited = {f["id"]: "Исправленный ответ №%s%s" % (f["no"], " к файлу №%s" % f["summary"]["parent_no"] if f["summary"].get("parent_no") else "")
              for f in km_files.list_files(conn, limit=1000) if f["kind"] == km_files.EDITED and f["no"]}
    out = []
    for card_id, day in marks.items():
        line = lines.get(card_id)
        if not line:
            continue
        last = events.get(card_id)
        method = _is_set(last[3]) if last else None
        file_id = files.get(last[0]) if last and method == FILE else None
        file_no = nos.get(file_id) if file_id else None
        if method is None:
            method, who = BEFORE, ""
        else:
            who = last[2]
        how = METHODS[method]
        if method == FILE:
            how = (edited[file_id] if file_id in edited else "Файл №%d «Отправил»" % file_no) if file_no else "Файл «%s» «Отправил»" % last[3][len(SENT_PREFIX):].strip("«» ")
        out.append({"id": card_id, "number": line["number"], "point": line["point"], "point_id": line["point_id"], "items": line["items"],
                    "pieces": line["pieces"], "day": day, "method": method, "how": how, "file_id": file_id, "file_no": file_no, "who": who})
    out.sort(key=lambda r: (r["day"], r["id"]), reverse=True)
    return out


def filtered(rows: List[dict], query: str = "", since: str = "", until: str = "", method: str = "", file_id: Optional[int] = None) -> List[dict]:
    """The search by № MIM (its digits), the day of the mark from / to, the way, the file whose «Отправил» put it («Файл №N»: `file_id`
    is that seen №)."""
    digits = re.sub(r"\D", "", query or "")
    out = []
    for r in rows:
        if digits and digits not in re.sub(r"\D", "", r["number"]):
            continue
        if since and r["day"] < since or until and r["day"] > until:
            continue
        if method and r["method"] != method:
            continue
        if file_id and r.get("file_no") != file_id:
            continue
        out.append(r)
    return out


def export(rows: List[dict]) -> bytes:
    """«Excel» of «Списано» as filtered."""
    import openpyxl
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Списано"
    sheet.append(("№ MIM", "Заказ", "Позиции", "Точка", "Шт", "Дата отметки", "Как отмечено", "Кто"))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for r in rows:
        sheet.append((r["number"], r["id"], "; ".join(r["items"]), r["point"], r["pieces"], r["day"], r["how"], r["who"]))
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"                    # a text starting with «=», «+», «-», «@» stays text, never a formula
    sheet.append(("Итого", len(rows), "", "", sum(r["pieces"] for r in rows), "", "", ""))
    sheet[sheet.max_row][0].font = Font(bold=True)
    for index, width in enumerate((12, 8, 60, 16, 6, 13, 24, 16), start=1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _ids(ids) -> List[int]:
    want = sorted({int(i) for i in ids})
    if len(want) > MAX_IDS:
        raise OrderError("Слишком много заказов: %d. За один раз — не больше %d." % (len(want), MAX_IDS))
    return want


def preview_unmark(conn, ids, today: date) -> dict:
    """«было → станет»: `take` — the marked orders (their date → пусто), `none` — the ids with no mark (nothing changes)."""
    want = _ids(ids)
    rows = {r["id"]: r for r in written(conn, today) if r["id"] in set(want)}
    return {"take": [rows[i] for i in want if i in rows], "none": [i for i in want if i not in rows]}


def unmark(conn, ids, reason: str, now: str, author: str) -> int:
    """«Снять отметку»: the mark → пусто only where it is still set, a record in each order's journal with the reason; one transaction."""
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise OrderError("Укажите причину: без неё отметку не снять.")
    want = _ids(ids)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        taken = []
        for card_id in want:
            cur = conn.execute("UPDATE order_card SET codes_written_off_at = '', updated_at = ? WHERE id = ? AND codes_written_off_at != ''",
                               (now, card_id))
            if cur.rowcount == 1:
                add_event(conn, card_id, now, author, "field", UNMARK_EVENT % reason)
                taken.append(card_id)
        if not taken:
            conn.rollback()
            raise OrderError("Снимать нечего: у выбранных заказов отметки «Списание» нет.")
        gone = set(taken)                                             # a mark a file put, taken off by hand: no more that file's
        for file_id, marked in conn.execute("SELECT id, marked FROM km_file WHERE status = ?", (km_files.SENT,)).fetchall():
            try:
                pairs = json.loads(marked or "[]")
                kept = [p for p in pairs if int(p[0]) not in gone]
            except (TypeError, ValueError, IndexError):
                continue
            if len(kept) != len(pairs):
                conn.execute("UPDATE km_file SET marked = ? WHERE id = ?", (json.dumps(kept), file_id))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_UNMARK, json.dumps({"removed": len(taken), "reason": reason, "orders": taken[:200]}, ensure_ascii=False)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(taken)


def presses(conn) -> List[dict]:
    """«История»: a press of «Массово по списку» (#202 or «Отметить списание выбранных») and of «Снять отметку» — the records of the
    journal of one time and one author — as one row {when, what, who, n, kind}."""
    groups: Dict[tuple, set] = {}
    for at, author, order_id, text in conn.execute(
            "SELECT at, author, order_id, text FROM order_event WHERE kind = 'field' AND (text = ? OR text LIKE ?)",
            (km_mark.EVENT, UNMARK_PREFIX + "%")):
        kind = "bulk" if text == km_mark.EVENT else "unmark"
        groups.setdefault((at, author, kind), set()).add(order_id)
    out = []
    for (at, author, kind), ids in groups.items():
        n = len(ids)
        word = "заказ" if n % 10 == 1 and n % 100 != 11 else ("заказа" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "заказов")
        what = ("Отметка кнопкой: %d %s" if kind == "bulk" else "Снята отметка: %d %s") % (n, word)
        out.append({"when": at, "what": what, "who": author, "n": n, "kind": kind})
    out.sort(key=lambda r: r["when"], reverse=True)
    return out
