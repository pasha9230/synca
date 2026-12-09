"""«Списание КМ → Загрузить исправленный ответ» (the owner 2026-12-09): the answer the panel made for a file of MIM, corrected by hand in
Excel and sent to MIM — the orders are marked by THAT file, not by the panel's answer.

The file: the table of the file of MIM (the headers «Наименование…», «Склад», «Кол-во / Итог», km_files.find_layout) with one or more
columns «Списание». The decision of the owner is the column he changed: next to a file №N — the column that differs most from the
answer the panel made for it; alone — the first one. The person can choose another column on the preview.

Each position (km_files.groups_of) gets the text of its cell read (parse) — «Списать» / «Списать N», «Списан …» (earlier: nothing),
«Не списывать …», «Не заказ …», «Вернули …»; a № MIM (6–8 digits) or a № of the invoice («26R-1698992», the order's «Номер
перемещения») in the text names the order itself. The orders offered: the sold orders of «К списанию» of that tyre (at the point of its
warehouse first), ticked only when the panel's own rule finds them exactly (km_files.answer_rows: the tyres of the orders = «Списать N»)
or when the text names them; else nothing is ticked and the person ticks (no guess). Orders marked already are shown, never ticked.

«Подтвердить и отметить»: the ticked orders become the orders of the file (kind «edited», its own №, the file kept as it came) and
km_files.send marks them as «Отправил» does — so «Отменить отправку», «Списано» and «История» work the same. The file №N it corrects
gets «заменён исправленным ответом» (no reminder «ответ не отправлен» for it any more)."""
from __future__ import annotations

import collections
import copy
import json
import re
from datetime import date
from typing import Dict, List, Optional

from . import km_files, km_queue
from .km_files import FileError, _text

HEAD = "списание"
PREVIEW_MAX = 400                    # positions shown at most (a file of MIM is a few dozen)
TRANSFER = re.compile(r"(?<![0-9A-Za-zА-Яа-яЁё])([0-9]{2}[A-ZА-ЯЁa-zа-яё]-[0-9]{4,10})(?![0-9])")
MIM = re.compile(r"(?<![0-9.\-/])([0-9]{6,8})(?![0-9.\-/])")
NEED = re.compile(r"^списать\s+(\d{1,4})")
WRITE, EARLIER, KEEP, FOREIGN, RETURNED, UNKNOWN, EMPTY = "write", "earlier", "keep", "foreign", "returned", "unknown", "empty"
KIND_NAMES = {WRITE: "Списать", EARLIER: "Списан ранее — пропуск", KEEP: "Не списывать", FOREIGN: "Не заказ ИМ", RETURNED: "Вернули поставщику",
              UNKNOWN: "Не понятно — не отмечается", EMPTY: "Пусто — не отмечается"}


def parse(text: str, n: int) -> dict:
    """The decision of a cell: {kind, need, mim: [...], transfer: [...]}."""
    raw = " ".join(str(text or "").split())
    t = raw.lower()
    transfer = [m.upper().replace("Р", "R") for m in TRANSFER.findall(raw)]       # «26Р-…» typed in Cyrillic is the Latin «26R-…»
    rest = TRANSFER.sub(" ", raw)
    mim = MIM.findall(rest)
    if not t:
        kind = EMPTY
    elif t.startswith("списать"):
        kind = WRITE
    elif t.startswith("списан"):                                      # «Списан вчерашним файлом», «списаны ранее»
        kind = EARLIER
    elif t.startswith("не списыв"):
        kind = KEEP
    elif t.startswith("не заказ"):
        kind = FOREIGN
    elif t.startswith("вернули"):
        kind = RETURNED
    else:
        kind = UNKNOWN
    got = NEED.match(t)
    return {"kind": kind, "need": int(got.group(1)) if got and kind == WRITE else n, "mim": mim, "transfer": transfer, "text": raw}


def read(data: bytes) -> dict:
    """The layout of the table and the columns «Списание» (from 1) with their letters."""
    layout = km_files.find_layout(data)
    if not layout:
        raise FileError("В файле не найдены колонки «Наименование…», «Склад», «Кол-во»: нужен ответ на файл MIM (та же таблица).")
    book = km_files._book(data)
    try:
        ws = book[layout["sheet"]]
        heads = [_text(v) for v in km_files._rows(ws, layout["head"])[layout["head"] - 1]]
    finally:
        book.close()
    cols = [j + 1 for j, v in enumerate(heads) if v.strip().lower() == HEAD]
    if not cols:
        raise FileError("В файле нет колонки «Списание»: нечего отмечать.")
    return {"layout": layout, "cols": cols, "heads": heads}


def _cells(data: bytes, layout: dict, rows: List[int], cols: List[int]) -> Dict[int, Dict[int, str]]:
    """row → col → the text of the cell."""
    want, out = set(rows), {}
    book = km_files._book(data)
    try:
        ws = book[layout["sheet"]]
        for number, values in enumerate(ws.iter_rows(min_row=1, max_row=max(want) if want else 1, values_only=True), start=1):
            if number in want:
                out[number] = {c: _text(values[c - 1]) if c <= len(values) else "" for c in cols}
    finally:
        book.close()
    return out


def guess(cols: List[int], cells: Dict[int, Dict[int, str]], groups: List[dict], parent: Optional[dict]) -> int:
    """The column of the owner: next to the panel's answer of the file №N — the one that differs most from it; else the first."""
    if not parent or len(cols) == 1:
        return cols[0]
    ours = {line.get("name"): " ".join(str(line.get("answer") or "").split()) for line in (parent.get("summary") or {}).get("lines") or []}
    if not ours:
        return cols[0]
    diff = {c: sum(1 for g in groups if g["name"] in ours and cells.get(g["row"], {}).get(c, "") != ours[g["name"]]) for c in cols}
    return max(cols, key=lambda c: (diff[c], -c))


def _orders_by(conn, mim: List[str], transfer: List[str]) -> List[int]:
    out: List[int] = []
    for number in mim:
        out += [r[0] for r in conn.execute("SELECT id FROM order_card WHERE TRIM(webmim_number) = ? ORDER BY id", (number,))]
    for number in transfer:
        out += [r[0] for r in conn.execute("SELECT id FROM order_card WHERE UPPER(TRIM(transfer_number)) = ? ORDER BY id", (number,))]
    return list(dict.fromkeys(out))


def _marks(conn, ids) -> Dict[int, str]:
    return km_files.marks_of(conn, ids) if ids else {}


def plan(conn, data: bytes, today: date, parent: Optional[dict] = None, col: Optional[int] = None, file_day: str = "") -> dict:
    """The preview: {cols, col, heads, rows: [{name, by, n, text, kind, kind_name, need, offer: [{id, number, point, qty, stage, ticked,
    marked, sold}], note, ticked_pcs}], ticked: [ids]} — nothing kept."""
    info = read(data)
    layout, cols = info["layout"], info["cols"]
    from . import order_points
    names = [p["name"] for p in order_points.list_points(conn)]
    groups, _total = km_files.groups_of(data, layout, names)
    if not groups:
        raise FileError("В файле нет позиций с количеством.")
    groups = groups[:PREVIEW_MAX]
    cells = _cells(data, layout, [g["row"] for g in groups], cols)
    col = col if col in cols else guess(cols, cells, groups, parent)
    day = file_day or (parent or {}).get("file_day") or ""
    brands = km_files.brand_map(conn)
    pool = km_files._units(conn, today, day, brands)
    exact, _totals, _go = km_files.answer_rows(groups, copy.deepcopy(pool), brands=brands)
    queue = {r["id"]: r for r in km_queue.queue(conn, today)}
    rows, ticked_all = [], []
    for g, line in zip(groups, exact):
        d = parse(cells.get(g["row"], {}).get(col, ""), g["n"])
        points = {p.lower() for _s, p, _q in g["by"] if p}
        found, match = km_files.units_of(pool, g, brands)
        units = [u for u in found if u["kind"] == "sold"]
        near = [u for u in units if u["point"].lower() in points] if points else []
        offer: Dict[int, dict] = collections.OrderedDict()
        for u in (near or units):
            o = offer.setdefault(u["order"], {"id": u["order"], "number": u["number"], "point": u["point"], "qty": 0, "stage": u["stage"],
                                              "ticked": False, "marked": "", "sold": True})
            o["qty"] += u["qty"]
        note = ""
        if d["kind"] == WRITE and (d["mim"] or d["transfer"]):
            named = _orders_by(conn, d["mim"], d["transfer"])
            marks = _marks(conn, named)
            offer = collections.OrderedDict()
            for i in named:
                r = queue.get(i)
                qty = sum(int(it["qty"]) for it in (r or {}).get("_card", {}).get("items", [])
                          if g["code"] and str(it.get("code") or "").upper() == g["code"] or g["rn"] and str(it.get("goods_id") or "") == g["rn"]
                          or km_files.key(it.get("name"), brands) == km_files.key(g["name"], brands))
                number = r["number"] if r else (conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (i,)).fetchone() or [""])[0]
                offer[i] = {"id": i, "number": number, "point": r["point"] if r else "", "qty": qty, "stage": r["stage"] if r else "",
                            "ticked": bool(r) and i not in marks and qty > 0, "marked": marks.get(i, ""), "sold": bool(r)}
            if any(o["sold"] and not o["marked"] and not o["qty"] for o in offer.values()):
                note = "В заказе из текста нет этой шины — проверьте номер; отметьте галочкой сами, если он верный."
            if not named:
                note = "Заказ из текста (%s) не найден в панели — выберите галочкой или впишите № MIM ниже." % ", ".join(d["mim"] + d["transfer"])
            elif not note and not any(o["ticked"] for o in offer.values()):
                note = "Заказ из текста уже отмечен или не продан — отмечать нечего."
        elif d["kind"] == WRITE:
            pick = [i for i in line["ids"] if i in offer]
            pcs = sum(offer[i]["qty"] for i in pick)
            if pick and pcs == d["need"]:
                for i in pick:
                    offer[i]["ticked"] = True
            elif not offer:
                note = "Проданный заказ этой шины не найден — отмечать нечего (впишите № MIM ниже, если знаете заказ)."
            else:
                note = "Нужно %d шт, найдено %d шт в %d зак. — выберите заказы галочками сами." % (
                    d["need"], sum(o["qty"] for o in offer.values()), len(offer))
        else:
            offer = collections.OrderedDict()
            note = {EARLIER: "Списан ранее — пропуск.", KEEP: "Не списываем.", FOREIGN: "Не заказ интернет-магазина — не отмечаем.",
                    RETURNED: "Вернули поставщику — не отмечаем.", UNKNOWN: "Текст не понятен — не отмечаем (можно отметить заказы по № MIM ниже).",
                    EMPTY: "Решения нет — не отмечаем."}[d["kind"]]
        ticked = [i for i, o in offer.items() if o["ticked"]]
        ticked_all += [i for i in ticked if i not in ticked_all]
        rows.append({"match": match, "code": g.get("code", ""), "name": g["name"], "row": g["row"], "by": g["by"], "n": g["n"], "text": d["text"], "kind": d["kind"],
                     "kind_name": KIND_NAMES[d["kind"]], "need": d["need"], "offer": list(offer.values()), "note": note,
                     "ticked_pcs": sum(offer[i]["qty"] for i in ticked)})
    return {"cols": [{"col": c, "letter": _letter(c), "head": info["heads"][c - 1]} for c in cols], "col": col, "rows": rows,
            "ticked": ticked_all, "layout": layout}


def _letter(col: int) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(col)


def store(conn, data: bytes, name: str, parent_id: Optional[int], file_day: str, now: str, author: str) -> int:
    """The file kept as it came (a draft «edited»: its № when confirmed); the preview reads it from here."""
    read(data)                                                          # refused here, never kept, when it is no such table
    parent = km_files.get_file(conn, parent_id) if parent_id else None
    if parent_id and (not parent or parent["kind"] != km_files.ANSWER or parent["status"] == km_files.DELETED):
        raise FileError("Исправить можно только ответ на файл MIM (не удалённый).")
    day = file_day or (parent or {}).get("file_day") or ""
    if not day:
        raise FileError("Укажите дату файла MIM: заказы, оформленные позже неё, в файле быть не могут.")
    cur = conn.execute("INSERT INTO km_file (kind, name, created_at, created_by, status, source, source_name, file_day, summary)"
                       " VALUES (?,?,?,?,?,?,?,?,?)", (km_files.EDITED, "", now, author, km_files.DRAFT, data, km_files._clean_name(name), day,
                                                      json.dumps({"parent": parent_id, "parent_no": parent["no"] if parent else None})))
    conn.commit()
    return cur.lastrowid


def _extra(conn, text: str, today: date) -> List[int]:
    """«Добавить заказы по № MIM»: each number → its sold orders of «К списанию»; a number not found or not sold is refused."""
    numbers = [n for n in re.split(r"[\s,;]+", str(text or "").strip()) if n]
    if len(numbers) > 200:
        raise FileError("Не больше 200 номеров за раз.")
    queue = {r["id"] for r in km_queue.queue(conn, today)}
    out, bad = [], []
    for n in numbers:
        found = [i for i in _orders_by(conn, [n] if n.isdigit() else [], [n.upper().replace("Р", "R")] if TRANSFER.fullmatch(n) else []) if i in queue]
        if found:
            out += found
        else:
            bad.append(n)
    if bad:
        raise FileError("Не найдены среди проданных неотмеченных заказов («К списанию»): %s." % ", ".join(bad[:20]))
    return out


def confirm(conn, file_id: int, ids, extra: str, col: int, today: date, day: str, now: str, author: str) -> dict:
    """«Подтвердить и отметить»: the ticked orders (and those of «Добавить по № MIM») become the file's orders; it gets its №, then
    km_files.send marks them (only the sold ones with the mark empty). The file №N it corrects is noted «заменён»."""
    f = km_files.get_file(conn, file_id)
    if not f or f["kind"] != km_files.EDITED:
        raise FileError("Файл не найден.")
    if f["status"] != km_files.DRAFT:
        raise FileError("Этот исправленный ответ уже подтверждён.")
    queue = {r["id"]: r for r in km_queue.queue(conn, today)}
    want = [i for i in dict.fromkeys([int(i) for i in ids] + _extra(conn, extra, today)) if i in queue]   # only the sold ones not marked
    if not want:
        raise FileError("Не отмечено ни одного заказа из «К списанию»: отметьте галочками или впишите № MIM.")
    orders = [{"id": i, "number": queue[i]["number"] if i in queue else ""} for i in want]
    summary = dict(f["summary"], col=col)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute("UPDATE km_file SET status = ?, orders = ?, summary = ?, data = source, name = ?, write_off = ?, no = %s"
                           " WHERE id = ? AND status = ?" % km_files.NEXT_NO,
                           (km_files.NEW, json.dumps(orders), json.dumps(summary, ensure_ascii=False),
                            "ispravlen-otvet-%s.xlsx" % (f["file_day"] or day), len(orders), file_id, km_files.DRAFT))
        if cur.rowcount != 1:
            conn.rollback()
            raise FileError("Этот исправленный ответ уже подтверждён.")
        parent = summary.get("parent")
        if parent:
            p = km_files.get_file(conn, parent)
            if p:
                conn.execute("UPDATE km_file SET summary = ? WHERE id = ?",
                             (json.dumps(dict(p["summary"], replaced_by=file_id), ensure_ascii=False), parent))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return km_files.send(conn, file_id, day, now, author)
