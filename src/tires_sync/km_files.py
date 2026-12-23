"""«Заказы → Списание КМ → Файлы / История» (the owner 2026-12-07, stage 2 of plans km): our file «На списание» of the orders ticked in
«К списанию», the answer to a file of MIM (what MIM may write off, what not, what is no order of ours), «Отправил» and «Отменить отправку».

The answer follows the rules the owner approved for the script of the sverka (km-sverka), the orders read from the panel, not from the
Google sheet: a position of the file is matched to the orders by the key of the tyre (key: the brand, the size, the model without the
indexes), the warehouse of MIM by its point (point_of), then the rest of it at any point. «Продано» — the orders of «К списанию» and those
not those marked already: as the script (v5), «уже списано» is no sale of this answer, such a tyre is «Не заказ ИМ»; «не списывать» — «Не реализовано» (ОТХ, согласование, на возврат, отмена после
приезда) and the orders not closed yet («Заказ оформлен», «Едет на точку», «На точке»); «вернули поставщику» — «Вернули поставщику».
Every sold position: «Списать»; part: «Списать N, не списывать M (точка)», yellow; none: «Не заказ интернет-магазина…», yellow. Nothing is
sent anywhere (the letters are stage 3)."""
from __future__ import annotations

import collections
import io
import json
import re
from datetime import date
from typing import Dict, List, Optional, Tuple

from . import km_mark, km_queue, orders
from .orders import OrderError, add_event

OURS, ANSWER = "ours", "answer"
EDITED = "edited"                   # «Загрузить исправленный ответ» (km_edited, the owner 2026-12-09)
DRAFT, NEW, SENT, DELETED = "draft", "new", "sent", "deleted"
STATUS_NAMES = {DRAFT: "ждёт выбора колонок", NEW: "не отправлен", SENT: "отправлен", DELETED: "удалён"}
FILE_MAX = 2 * 1024 * 1024          # the panel takes no body over 2 MB (MAX_CONTENT_LENGTH): a file of MIM is a few hundred rows
ROWS_MAX = 5000                     # rows of the file of MIM read at most
HEAD_ROWS = 20                      # the header is looked for in the first rows
UNZIP_MAX = 30 * 1024 * 1024        # an .xlsx is a zip: what it unpacks to at most (a «zip bomb» of a few KB unpacks to gigabytes)
ZIP_PARTS = 1000
COLS_MAX = 200
NAME_MAX = 80
WHO_KEY = "km_answer_who"           # app_state: who sorts «Не заказ интернет-магазина» out, the last one typed (a name: never in the code)
WHO_MAX = 40
ACTION_FILE = "orders_km_file"
ACTION_ANSWER = "orders_km_answer"
ACTION_SENT = "orders_km_sent"
ACTION_UNSENT = "orders_km_unsent"
ACTION_DELETE = "orders_km_file_delete"
SENT_EVENT = "Списание кодов маркировки отмечено: отправлен файл «%s»"
UNSENT_EVENT = "Отметка списания кодов маркировки снята: отменена отправка файла «%s»"
AUTO = "авто"                         # the author of a file the schedule made (km_auto.AUTHOR)
MARK_WORDS = "%кодов маркировки%"      # every record of the mark in an order's journal: km_mark, the card (orders.MARKS), these two


def _last_mark_event(conn, card_id: int) -> int:
    row = conn.execute("SELECT MAX(id) FROM order_event WHERE order_id = ? AND text LIKE ?", (card_id, MARK_WORDS)).fetchone()
    return int(row[0] or 0)
# The columns of our file «На списание» (the owner 2026-12-09: chosen with ticks and their order in «Расписание и отправка», kept in
# km_auto settings, used by the button and by the schedule): key → (the head in the file, the name in the panel, the width).
COLUMNS = (("name", "Позиция", "Наименование (позиция)", 60), ("point", "Точка", "Точка (куда заказывали)", 16), ("qty", "Шт", "Количество, шт", 6),
           ("number", "№ MIM", "№ MIM", 12), ("bonus", km_queue.BONUS_HEAD, "Ожидаемый бонус ₽", 16),
           ("sold", "Дата реализации", "Дата реализации (вход в «Выполнено» / «Отправлен в ТК»)", 14),
           ("order", "№ заказа панели", "№ заказа панели", 10), ("code", "Код позиции", "Код позиции", 14), ("stage", "Этап", "Этап заказа", 16),
           ("buy", "Закупка MIM ₽ за шт", "Закупка MIM ₽ за шт", 14))
COL = {c[0]: c for c in COLUMNS}
DEFAULT_COLUMNS = ("name", "point", "qty", "number", "bonus")
SUMMED = ("qty", "bonus")                  # «Итого» sums these; the others stay empty in it
HEADS = tuple(COL[k][1] for k in DEFAULT_COLUMNS)
PEEK_ROWS = 10


def columns_of(keys) -> List[str]:
    """The known keys in their order, each once; none — the default columns."""
    out = [k for k in dict.fromkeys(str(k) for k in (keys or [])) if k in COL]
    return out or list(DEFAULT_COLUMNS)
ANSWER_HEAD = "Списание"
OPEN = ("placed", "moving", "at_point")       # the orders not closed: their tyres are on the way or wait at the point
TOTAL_WORDS = ("общий итог", "итого", "итог")
QTY_HEADS = ("общий итог", "итого", "итог", "количество", "кол-во", "количество в основной еи")

# The warehouses of MIM are named apart from the points (the owner 2026-12-07, the script of the sverka): a part of the warehouse's name → the
# point it is. A warehouse named exactly as a point needs no line here; any other is «склад не распознан».
WAREHOUSES = {"Руст": "Руставели", "Янин": "Янино", "Казак": "Юнона"}
BRANDS = {"кумхо": "kumho", "гиславед": "gislaved", "кордиант": "cordiant", "пирелли": "pirelli", "тунга": "tunga", "ikon": "ikon",
          "viatti": "viatti", "landsail": "landsail", "sailun": "sailun", "magnetto": "magnetto", "attar": "attar", "nexen": "nexen",
          "doublestar": "doublestar", "нокиан": "nokian", "икон": "ikon",      # the script's and two Russian spellings more
          "даблстар": "doublestar", "виатти": "viatti", "ikon tyres": "ikon"}  # the owner 2026-12-09; more in «Написания брендов» (km_auto)


def brand_map(conn=None) -> Dict[str, str]:
    """The spellings of the brands → one Latin name: BRANDS and those the owner added in «Расписание и отправка → Написания брендов»."""
    out = dict(BRANDS)
    if conn is not None:
        from . import km_auto
        out.update(km_auto.settings(conn).get("brands") or {})
    return out


def code_of(value) -> str:
    """«Код производителя» of a file of MIM: «И\\TS77956» → «TS77956» (the letter of the brand before «\\» dropped), the case kept."""
    s = _text(value)
    return s.rsplit("\\", 1)[-1].strip().upper() if s else ""
DROP = {"ш", "xl", "cn", "korea", "tyres", "ikon", "wintercraft", "id"}        # as the script
_SIZE = re.compile(r"(\d{3})\s*/\s*(\d{2})\s*(?:/|\s*z?r)\s*(\d{2})(?:c(?![a-zа-я\d]))?")     # «16C» stuck to it: the size
_LOAD = re.compile(r"\d{2,3}(/\d{2,3})?c?")
_LOAD_SPEED = re.compile(r"\d{2,3}(/\d{2,3})?c?[a-zа-я]")


class FileError(OrderError):
    pass


# ---- the key of a tyre and the warehouse ----------------------------------------------------------------------------------------------

def key(name, brands: Optional[Dict[str, str]] = None) -> str:
    """The tyre as the script of the sverka reads it (km_sverka.key, the owner 2026-12-07): the brand (its Russian spelling too), the size
    «205/55/16» and the words after it in their order, «-» and «.» dropped (WI-51 = WI51), without the words of DROP, the index of speed
    right after the size and the index of load. Changes (the reviews of 2026-12-07): the size written «205/55 R16» is the same size; the
    indexes are dropped only right after the size, written apart or together («T 94» = «94T», «107/105R», «94C») — any number of the
    model further stays (Nord*Frost 100 ≠ 200, Hakkapeliitta 9 ≠ 10)."""
    s = " ".join(str(name or "").replace("\\", " ").lower().split())
    brands = BRANDS if brands is None else brands
    for spelling in sorted((b for b in brands if " " in b), key=len, reverse=True):     # «ikon tyres»: a spelling of more words first
        if s == spelling or s.startswith(spelling + " "):
            s = brands[spelling] + s[len(spelling):]
            break
    words = s.split()
    if not words:
        return ""
    brand = brands.get(words[0], words[0])
    if brand == "magnetto":
        found = re.search(r"\[([^\]]+)\]", s)
        return "magnetto " + (found.group(1).replace(" ", "") if found else s)
    found = _SIZE.search(s)
    size = "%s/%s/%s" % found.groups() if found else ""
    rest = s[found.end():] if found else s
    toks = [t for t in re.sub(r"[-.]", "", rest).split() if t not in DROP]
    speed = load = False                                               # right after the size: «T 94», «94 T», «94T», «107/105R», «94C»
    while toks:
        if not speed and re.fullmatch(r"[a-zа-я]", toks[0]):
            speed = True
        elif not load and _LOAD.fullmatch(toks[0]):
            load = True
        elif not load and not speed and _LOAD_SPEED.fullmatch(toks[0]):
            load = speed = True
        else:
            break
        toks = toks[1:]
    return "%s %s %s" % (brand, size, " ".join(toks))


def point_of(stock, names: List[str], words: Optional[Dict[str, str]] = None) -> str:
    """The point of a warehouse of MIM: the point's own name exactly (the case and the spaces aside), else a word of WAREHOUSES in the
    warehouse's name; else "" — «склад не распознан», never a guess (a short name of a point inside another name is no match)."""
    low = " ".join(str(stock or "").split()).lower()
    if not low:
        return ""
    for name in names:
        if " ".join(name.split()).lower() == low:
            return name
    for part, target in (WAREHOUSES if words is None else words).items():
        if part.lower() in low:
            return next((n for n in names if " ".join(n.split()).lower() == target.lower()), target)
    return ""


# ---- reading the file of MIM ------------------------------------------------------------------------------------------------------------

def _book(data: bytes, read_only: bool = True):
    try:
        import openpyxl
    except ImportError:                                                 # pragma: no cover - a dependency of the project
        raise FileError("На сервере нет библиотеки openpyxl: файл не прочитать.")
    if not data:
        raise FileError("Выберите файл .xlsx от MIM.")
    if len(data) > FILE_MAX:
        raise FileError("Файл больше %d МБ: такой файл MIM не присылает, проверьте его." % (FILE_MAX // (1024 * 1024)))
    _unzip_size(data)
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=read_only, data_only=True)
    except Exception:                                                   # zipfile, xml, openpyxl: no table of Excel
        raise FileError(_NO_TABLE)
    if read_only:
        for ws in book.worksheets:                                     # the dimension the sheet declares, before its cells are read
            if (ws.max_row or 0) > ROWS_MAX + HEAD_ROWS or (ws.max_column or 0) > COLS_MAX:
                book.close()
                raise FileError("На листе «%s» слишком много строк или колонок (%s × %s): такой файл здесь не разобрать."
                                % (ws.title, ws.max_row, ws.max_column))
    return book


_NO_TABLE = "Не удалось прочитать файл: нужен .xlsx (Excel). Старый .xls сохраните в Excel как .xlsx."


TABLE_UNZIP_MAX = 400 * 1024 * 1024   # the bigger tables (money: up to 16 MB packed, the sale: 5 MB): a real export, never gigabytes


def unzip_too_big(data: bytes, limit: int = UNZIP_MAX) -> bool:
    """An .xlsx that would unpack past `limit` or holds more than ZIP_PARTS parts, by the sizes the zip declares (zipfile never reads a
    part past its declared size); not a zip at all: False — the reader of the table says it is no table. Every upload of a table asks it
    before openpyxl (audit 2026-12-23: a «zip bomb» of 2 MB unpacks to gigabytes in the memory of the panel)."""
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            parts = box.infolist()
    except Exception:
        return False
    return len(parts) > ZIP_PARTS or sum(p.file_size for p in parts) > limit


def _unzip_size(data: bytes) -> None:
    """The sizes the zip itself declares, before anything is unpacked: too much — refused."""
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            parts = box.infolist()
    except Exception:
        raise FileError(_NO_TABLE)
    if len(parts) > ZIP_PARTS or sum(p.file_size for p in parts) > UNZIP_MAX:
        raise FileError("Файл распаковывается больше чем в %d МБ: это не выгрузка MIM, файл не принят." % (UNZIP_MAX // (1024 * 1024)))


def _text(value) -> str:
    return " ".join(str(value if value is not None else "").split())


def _rows(ws, upto: int) -> List[tuple]:
    out = []
    for values in ws.iter_rows(max_row=upto, values_only=True):
        out.append(tuple(values))
        if len(out) >= upto:
            break
    return out


def find_layout(data: bytes) -> Optional[dict]:
    """{sheet, head, name, stock, qty} (the row of the header and the columns, from 1) found by the headers «Наименование…», «Склад» and
    «Общий итог» / «Количество» (the last such column) in the first HEAD_ROWS rows of a sheet; None — not found: chosen by hand."""
    book = _book(data)
    try:
        for ws in book.worksheets:
            for number, values in enumerate(_rows(ws, HEAD_ROWS), start=1):
                vals = [_text(v).lower() for v in values]
                name = next((j for j, v in enumerate(vals) if v.startswith("наименование")), None)
                stock = next((j for j, v in enumerate(vals) if v == "склад"), None)
                qty = [j for j, v in enumerate(vals) if v in QTY_HEADS]
                if name is not None and stock is not None and qty:
                    code = next((j for j, v in enumerate(vals) if v == "код производителя"), None)
                    rn = next((j for j, v in enumerate(vals) if v == "rn модификации"), None)
                    out = {"sheet": ws.title, "head": number, "name": name + 1, "stock": stock + 1, "qty": qty[-1] + 1}
                    out.update({k: j + 1 for k, j in (("code", code), ("rn", rn)) if j is not None})
                    return out
    finally:
        book.close()
    return None


def day_in_file(data: bytes) -> str:
    """The day written in the file before its table («Остатки на 03.12.2026»): one day only, else "" — never a guess."""
    found = set()
    book = _book(data)
    try:
        for ws in book.worksheets[:3]:
            for values in _rows(ws, 5):
                for value in values:
                    for d, m, y in re.findall(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{4})(?!\d)", _text(value)):
                        try:
                            found.add(date(int(y), int(m), int(d)).isoformat())
                        except ValueError:
                            pass
    finally:
        book.close()
    return found.pop() if len(found) == 1 else ""


def glance(data: bytes, rows: int = 12) -> List[dict]:
    """The first rows of each sheet, for the form that chooses the columns by hand."""
    book = _book(data)
    try:
        return [{"sheet": ws.title, "rows": [[_text(v)[:40] for v in r[:12]] for r in _rows(ws, rows)]} for ws in book.worksheets[:10]]
    finally:
        book.close()


def _qty(value) -> int:
    try:
        number = float(str(value).replace(",", ".").replace(" ", "").replace(" ", "")) if value not in (None, "") else 0.0
    except ValueError:
        return 0
    return int(round(number)) if number > 0 else 0


def groups_of(data: bytes, layout: dict, names: List[str]) -> Tuple[List[dict], int]:
    """The positions of the file: {name, row, end (the rows it takes), by: [(warehouse, point, qty)], n}, and the row of «Общий итог»
    (None: the last row). A position is a row with a name; the rows below with none are its other warehouses (the view of a pivot);
    the same name on the next row is the same position (the flat view)."""
    book = _book(data)
    try:
        if layout["sheet"] not in book.sheetnames:
            raise FileError("В файле нет листа «%s»." % layout["sheet"])
        ws = book[layout["sheet"]]
        head, c_name, c_stock, c_qty = int(layout["head"]), int(layout["name"]), int(layout.get("stock") or 0), int(layout["qty"])
        c_code, c_rn = int(layout.get("code") or 0), int(layout.get("rn") or 0)
        groups, cur, total_row = [], None, None
        for number, values in enumerate(ws.iter_rows(min_row=head + 1, values_only=True), start=head + 1):
            if number - head > ROWS_MAX:
                raise FileError("В файле больше %d строк: такой файл не разобрать здесь." % ROWS_MAX)

            def cell(col):
                return values[col - 1] if 0 < col <= len(values) else None
            name, stock, total = _text(cell(c_name)), _text(cell(c_stock)) if c_stock else "", cell(c_qty)
            if name.lower() in TOTAL_WORDS:
                total_row = number
                break
            if not name and c_stock and not stock and groups and _qty(total) == sum(g["n"] for g in groups):
                total_row = number                      # «Общий итог» without its word (2026-12-09: the sum alone under the table)
                break
            if name and cur and name == cur["name"]:
                name = ""
            if name:
                cur = {"name": name, "row": number, "end": number, "by": [], "n": 0, "code": code_of(cell(c_code)) if c_code else "",
                       "rn": _text(cell(c_rn)) if c_rn else ""}
                groups.append(cur)
            if cur is None:
                continue
            q = _qty(total)
            if q or name:
                cur["end"] = number
            if q:
                cur["by"].append((stock, point_of(stock, names), q))
                cur["n"] += q
        return groups, total_row
    finally:
        book.close()


# ---- the orders of the panel ------------------------------------------------------------------------------------------------------------

def _units(conn, today: date, file_day: str, brands: Optional[Dict[str, str]] = None) -> Dict[str, List[dict]]:
    """key → the tyres of the orders: {order, number, point, kind (sold / returned / keep), marked, open, qty, left}; only the orders made
    on `file_day` or before (a later one cannot be in the file of MIM)."""
    lines: List[Tuple[dict, str, bool, bool]] = []
    for r in km_queue.queue(conn, today):
        lines.append((r, "sold", False, False))
    queued = {r["id"] for r, *_ in lines}
    open_ids = [r[0] for r in conn.execute(
        "SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (?, ?, ?) AND TRIM(c.webmim_number) != ''"
        " ORDER BY c.id", OPEN)]
    more = km_queue._lines(conn, [i for i in open_ids if i not in queued], today)
    lines += [(more[i], "keep", False, True) for i in open_ids if i in more]
    for r in km_queue.unrealized(conn, today):
        lines.append((r, "returned" if r["kind"] == km_queue.RETURNED else "keep", False, False))
    from . import calc_terms
    pool: Dict[str, List[dict]] = collections.defaultdict(list)
    for r, kind, marked, still in lines:
        if file_day and calc_terms.order_day(conn, r["_card"]) > file_day:      # the day the Google sheet takes: the WebMIM invoice
            continue
        for item in r["_card"]["items"]:
            qty = int(item["qty"])
            if qty >= 1:
                unit = {"order": r["id"], "number": r["number"], "point": r["point"] or "", "kind": kind,
                        "marked": marked, "open": still, "stage": r["stage"], "qty": qty, "left": qty}
                pool[key(item.get("name"), brands)].append(unit)       # the same unit under its codes: one count of the tyres it has left
                if str(item.get("goods_id") or "").strip():
                    pool["rn:" + str(item["goods_id"]).strip()].append(unit)
                if str(item.get("code") or "").strip():
                    pool["code:" + str(item["code"]).strip().upper()].append(unit)
    for units in pool.values():
        units.sort(key=lambda u: (u["kind"] != "sold", u["marked"], u["open"], u["order"]))
    return pool


def units_of(pool: Dict[str, List[dict]], g: dict, brands: Optional[Dict[str, str]] = None) -> Tuple[List[dict], str]:
    """The tyres of a position of the file (the owner 2026-12-09): by «RN модификации» (the id of the position of the order), else by
    «Код производителя» (its code of MIM), else by the name (key). Returns (units, "rn" / "code" / "name" / "")."""
    by_rn = pool.get("rn:" + g["rn"], []) if g.get("rn") else []
    by_code = pool.get("code:" + g["code"], []) if g.get("code") else []
    by_name = pool.get(key(g["name"], brands), [])
    match = "rn" if by_rn else "code" if by_code else "name" if by_name else ""
    out, seen = [], set()                     # the review of 2026-12-09: an order with no code (out of the feed) is still found by its name
    for u in by_rn + by_code + by_name:       # the same unit under several keys: once (its `left` is one count)
        if id(u) not in seen:
            seen.add(id(u))
            out.append(u)
    out.sort(key=lambda u: (u["kind"] != "sold", u["marked"], u["open"], u["order"]))
    return out, match


def _take(units: List[dict], kind: str, need: int, point: Optional[str], used: list) -> int:
    """Up to `need` tyres of the kind from the units at the point (None: at any point), the oldest order first."""
    got = 0
    for u in units:
        if need - got <= 0:
            break
        if u["kind"] != kind or u["left"] <= 0:
            continue
        if point is not None and u["point"].lower() != point.lower():
            continue
        q = min(u["left"], need - got)
        u["left"] -= q
        got += q
        used.append((u, q))
    return got


def foreign_text(who: str) -> str:
    who = " ".join(str(who or "").split())[:WHO_MAX]
    return "Не заказ интернет-магазина. Разобраться с точками." + (" %s" % who if who else "")


def answer_rows(groups: List[dict], pool: Dict[str, List[dict]], who: str = "", brands: Optional[Dict[str, str]] = None) -> Tuple[List[dict], dict, List[dict]]:
    """The answer of each position (the rules the owner approved, km-sverka): the tyres of the file at a warehouse are the sold ones at
    its point first, then «вернули», then «не списывать» there; what is left — the same at any point; what is left then is no order of
    ours. Returns the lines {name, by, n, answer, yellow, sold, returned, keep, left, notes, orders, ids, found, mismatch}, the totals
    (with `mismatch`) and the orders that go as «Списать».
    «Отправил» marks exactly the orders found for a line «Списать» (the owner 2026-12-08, the final rule): the sold orders the answer
    shows for it, fixed here — the answer, its preview and the marks are the same orders, never counted again at «Отправил». When their
    tyres (the whole orders, `found`) are not the «Списать N» of the line (an order the file names only a part of), the line is marked
    not at all: «нужно N шт, найдено K шт: заказы …» for a person, nothing is guessed; such an order is marked by no other line either."""
    lines, totals, notes, unknown = [], collections.Counter(), [], []
    mismatch: List[dict] = []
    numbers: Dict[int, str] = {}
    found_of: List[List[int]] = []
    for g in groups:
        units, match = units_of(pool, g, brands)
        used: list = []
        sold = returned = 0
        keep: Dict[str, int] = collections.OrderedDict()
        rest_by = []
        for _stock, point, n in g["by"]:
            left = n
            for kind in ("sold", "returned", "keep"):
                got = _take(units, kind, left, point, used) if point else 0
                left -= got
            rest_by.append(left)
        rest = sum(rest_by)
        for kind in ("sold", "returned", "keep"):
            if rest <= 0:
                break
            rest -= _take(units, kind, rest, None, used)
        flags = []
        for u, q in used:
            if u["kind"] == "sold":
                sold += q
            elif u["kind"] == "returned":
                returned += q
            else:
                where = u["point"] or "точка не указана"
                keep[where] = keep.get(where, 0) + q
                if u["open"]:
                    flags.append("заказ %s не закрыт (%s)" % (u["number"] or "№%d" % u["order"], u["stage"]))
        left = max(0, g["n"] - sold - returned - sum(keep.values()))
        parts = []
        if sold and sold == g["n"]:
            parts.append("Списать")
        elif sold:
            parts.append("Списать %d" % sold)
        if returned:
            parts.append("вернули поставщику %d" % returned)
        if keep:
            parts.append("не списывать " + ", ".join("%d (%s)" % (q, p) for p, q in keep.items()))
        if left:
            text = foreign_text(who)
            parts.append(text if left == g["n"] else text.replace("магазина.", "магазина %d шт." % left, 1))
        found: Dict[int, int] = collections.OrderedDict()              # the orders found for «Списать» → their tyres of this position
        seen_units = set()
        for u, q in used:
            if u["kind"] == "sold":
                if id(u) not in seen_units:                             # a unit taken at its point and then at any point: once
                    seen_units.add(id(u))
                    found[u["order"]] = found.get(u["order"], 0) + u["qty"]
                numbers[u["order"]] = u["number"]
        whole = sum(found.values())
        bad = bool(found) and whole != sold
        if bad:
            mismatch.append({"name": g["name"], "need": sold, "found": whole,
                             "orders": [numbers[i] or "№%d" % i for i in found]})
        found_of.append(list(found))
        lines.append({"ids": [] if bad else list(found), "found": whole, "mismatch": bad, "name": g["name"], "row": g["row"], "end": g["end"], "by": [[s, p, q] for s, p, q in g["by"]], "n": g["n"],
                      "answer": ", ".join(parts), "match": match, "yellow": bool(keep or left), "sold": sold, "returned": returned,
                      "keep": sum(keep.values()), "left": left, "notes": flags,
                      "orders": ["%s · %s · %d шт · %s" % (u["number"] or "№%d" % u["order"], u["point"] or "—", q, u["stage"]) for u, q in used][:20]})
        for stock, point, _n in g["by"]:
            if stock and not point and stock not in unknown:
                unknown.append(stock)
        totals["pieces"] += g["n"]
        totals["sold"] += sold
        totals["returned"] += returned
        totals["keep"] += sum(keep.values())
        totals["left"] += left
        notes += flags
    doubt = {i for line, ids in zip(lines, found_of) if line["mismatch"] for i in ids}
    for line in lines:                                                  # an order of a line in doubt: marked by no line
        line["ids"] = [i for i in line["ids"] if i not in doubt]
    taken = sorted({i for line in lines for i in line["ids"]})
    return (lines, dict(totals, notes=notes, unknown=unknown, mismatch=mismatch),
            [{"id": i, "number": numbers.get(i, "")} for i in taken])


def total_lines(totals: dict, who: str = "") -> List[str]:
    out = ["Итого (всего в файле %d шт):" % totals.get("pieces", 0),
           "Не заказ интернет-магазина (разобраться с точками%s): %d шт" % (", " + who if who else "", totals.get("left", 0)),
           "Списать: %d шт" % totals.get("sold", 0),
           "Не списывать: %d шт (лежат на точках, вернём или спишем позже)" % totals.get("keep", 0)]
    if totals.get("returned"):
        out.append("Вернули поставщику: %d шт" % totals["returned"])
    if totals.get("unknown"):
        out.append("Склад не распознан: %s" % ", ".join(totals["unknown"]))
    return out + ["Комментарий: %s" % n for n in totals.get("notes", [])]


def _safe(cell) -> None:
    if isinstance(cell.value, str):
        cell.data_type = "s"                    # a text starting with «=», «+», «-», «@» stays text, never a formula


def answer_book(data: bytes, layout: dict, lines: List[dict], totals: dict, total_row: Optional[int], who: str = "") -> bytes:
    """The file of MIM (values only: no formula of it is kept) with the column «Списание» after the last one: the answer of a position
    in its first row, the rows of its other warehouses merged; yellow where not all is written off; «Итого» under the table."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    book = _book(data, read_only=False)
    ws = book[layout["sheet"]]
    for row in ws.iter_rows():
        for cell in row:
            _safe(cell)
    col = ws.max_column + 1
    yellow = PatternFill("solid", fgColor="FFFF00")
    head = ws.cell(int(layout["head"]), col, ANSWER_HEAD)
    head.font = Font(bold=True)
    ws.column_dimensions[get_column_letter(col)].width = 55
    for line in lines:
        if line["end"] > line["row"]:
            ws.merge_cells(start_row=line["row"], start_column=col, end_row=line["end"], end_column=col)
        cell = ws.cell(line["row"], col, line["answer"])
        _safe(cell)
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        if line["yellow"]:
            cell.fill = yellow
    r = (total_row or ws.max_row) + 2
    for text in total_lines(totals, who):
        cell = ws.cell(r, 1, text)
        _safe(cell)
        cell.font = Font(bold=True)
        r += 1
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ---- the files --------------------------------------------------------------------------------------------------------------------------

def _clean_name(name: str) -> str:
    name = re.sub(r"[^\w .()\-]", "_", str(name or "").strip())[:NAME_MAX]
    return name or "file.xlsx"


def table(rows: List[dict], columns=DEFAULT_COLUMNS) -> Tuple[List[str], List[list], list]:
    """The heads, the lines and «Итого» of our file with these columns (the default: Позиция, Точка, Шт, № MIM, Ожидаемый бонус ₽).
    «Итого» sums the quantity and the bonus (the bonus empty when no line has one); its word stands in the first column not summed."""
    columns = columns_of(columns)
    body = [[r.get(k) for k in columns] for r in rows]
    total: list = []
    for k in columns:
        if k == "qty":
            total.append(sum(int(r.get("qty") or 0) for r in rows))
        elif k == "bonus":
            known = [r["bonus"] for r in rows if r.get("bonus") is not None]
            total.append(round(sum(known), 2) if known else None)
        else:
            total.append("")
    word = next((i for i, k in enumerate(columns) if k not in SUMMED), None)
    if word is not None:
        total[word] = "Итого"
    return [COL[k][1] for k in columns], body, total


def ours_book(rows: List[dict], columns=DEFAULT_COLUMNS) -> bytes:
    """«На списание»: the chosen columns (table), «Итого» of the numbers under it."""
    import openpyxl
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter
    columns = columns_of(columns)
    heads, body, total = table(rows, columns)
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "На списание"
    ws.append(heads)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for line in body:
        ws.append(line)
        for cell in ws[ws.max_row]:
            _safe(cell)
    ws.append(total)
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for index, k in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(index)].width = COL[k][3]
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def pending_ids(conn) -> set:
    """The orders of our files «не отправлен»: none of them goes into another file until that one is sent (the review of 2026-12-07)."""
    out = set()
    for (orders_json,) in conn.execute("SELECT orders FROM km_file WHERE kind = ? AND status = ?", (OURS, NEW)):
        try:
            out.update(int(o["id"]) for o in json.loads(orders_json or "[]"))
        except (ValueError, TypeError, KeyError):
            continue
    return out


NEXT_NO = "(SELECT COALESCE(MAX(no), 0) + 1 FROM km_file)"     # the next seen № in the same statement: two files at once never share it


def _queue_rows(conn, ids, today: date) -> list:
    """The lines of «К списанию» of these orders, without those in a file not sent yet (FileError when none is left)."""
    want = {int(i) for i in ids}
    rows = [r for r in km_queue.queue(conn, today) if r["id"] in want]
    if not rows:
        raise FileError("Отметьте галочками заказы из очереди «К списанию».")
    pending = pending_ids(conn)
    rows = [r for r in rows if r["id"] not in pending]
    if not rows:
        raise FileError("Отмеченные заказы уже в файле на списание, который не отправлен: отправьте его («Отправил») — новый файл не нужен.")
    return rows


def _lines(conn, rows) -> List[dict]:
    """A line a position with every column the file can have."""
    from . import calc_terms
    terms, pricing = calc_terms.list_terms(conn), calc_terms.pricing_of(conn)
    lines = []
    for r in rows:
        for item in r["_card"]["items"]:
            got = km_queue.bonus(conn, dict(r["_card"], items=[item]), terms, pricing)["sum"]
            lines.append({"name": item["name"], "point": r["point"], "qty": int(item["qty"]), "number": r["number"], "bonus": got,
                          "sold": _ru(r["since"]), "order": r["id"], "code": item.get("code") or item.get("goods_id") or "",
                          "stage": r["stage"], "buy": item.get("supplier_price")})
    return lines


def chosen_columns(conn) -> List[str]:
    from . import km_auto
    return columns_of(km_auto.settings(conn).get("columns"))


def pick(conn, today: date, since: str = "", until: str = "", older: Optional[int] = None) -> List[int]:
    """«Сформировать сейчас» (the owner 2026-12-09): the orders of «К списанию» not in a file not sent — the day of the sale from `since`
    to `until` (yyyy-mm-dd, either may be empty) and/or sold more than `older` days ago; nothing given — the whole queue."""
    pending = pending_ids(conn)
    out = []
    for r in km_queue.queue(conn, today):
        if r["id"] in pending:
            continue
        day = str(r["since"] or "")[:10]
        if since and day < since or until and day > until:
            continue
        if older is not None and not (r["days"] is not None and r["days"] > older):
            continue
        out.append(r["id"])
    return out


def preview_ours(conn, ids, today: date, columns=None) -> dict:
    """The file before it is made: the heads, the first lines, «Итого», how many orders and lines (nothing kept)."""
    rows = _queue_rows(conn, ids, today)
    lines = _lines(conn, rows)
    columns = columns_of(columns if columns is not None else chosen_columns(conn))
    heads, body, total = table(lines, columns)
    return {"heads": heads, "rows": body[:PEEK_ROWS], "total": total, "lines": len(body), "orders": len(rows), "columns": columns,
            "pieces": sum(line["qty"] for line in lines), "ids": [r["id"] for r in rows]}


def make_ours(conn, ids, today: date, now: str, author: str, commit: bool = True, columns=None) -> int:
    """«Сформировать файл на списание» of the orders ticked in «К списанию» (only those still there and in no file not sent yet): a line
    a position, the columns of the settings (`columns` — these instead). `commit` False: the caller saves it with its own record (km_auto:
    the slot of the schedule). The file gets the next seen №."""
    rows = _queue_rows(conn, ids, today)
    lines = _lines(conn, rows)
    data = ours_book(lines, columns if columns is not None else chosen_columns(conn))
    pieces = sum(line["qty"] for line in lines)
    cur = conn.execute("INSERT INTO km_file (kind, name, created_at, created_by, status, data, pieces, write_off, orders, no)"
                       " VALUES (?,?,?,?,?,?,?,?,?,%s)" % NEXT_NO,
                       (OURS, "na-spisanie-%s.xlsx" % today.isoformat(), now, author, NEW, data, pieces, pieces,
                        json.dumps([{"id": r["id"], "number": r["number"]} for r in rows])))
    no = conn.execute("SELECT no FROM km_file WHERE id = ?", (cur.lastrowid,)).fetchone()[0]
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_FILE, json.dumps({"file": cur.lastrowid, "no": no, "orders": len(rows), "pieces": pieces})))
    if commit:
        conn.commit()
    return cur.lastrowid


def peek(data: bytes, rows: int = PEEK_ROWS, layout: Optional[dict] = None) -> dict:
    """«Предпросмотр» of a file made (before «Скачать» / sending): the heads, the first lines, the lines «Итого». Our file: the first
    sheet, the heads in row 1; an answer: the sheet and the row of the heads of its file of MIM (`layout`), the rows above them left out."""
    book = _book(data)
    ws = book[layout["sheet"]] if layout and layout.get("sheet") in book.sheetnames else book.worksheets[0]
    at = max(1, int((layout or {}).get("head") or 1))
    got = _rows(ws, ROWS_MAX)[at - 1:]
    head = [_text(v) for v in got[0]] if got else []
    body = [list(r) for r in got[1:]]
    filled = [r for r in body if any(_text(v) for v in r)]
    first = next((i for i, r in enumerate(filled) if any(_text(v).lower().startswith(TOTAL_WORDS) for v in r)), len(filled))
    lines, totals = filled[:first], filled[first:]          # from the first «Итого» on: the totals and the summary under them
    return {"heads": head, "rows": [[_text(v) for v in r] for r in lines[:rows]], "more": max(0, len(lines) - rows),
            "totals": [[_text(v) for v in r] for r in totals]}


def upload(conn, data: bytes, name: str, file_day: str, who: str, today: date, now: str, author: str) -> int:
    """«Загрузить файл MIM»: kept as it came; the columns found by the headers — the answer at once, else the file waits (draft) for
    the columns chosen by hand (set_layout)."""
    layout = find_layout(data)                                         # also checks it is a table at all
    file_day = file_day or day_in_file(data)
    if not file_day:
        raise FileError("Укажите дату файла MIM: заказы, оформленные позже неё, в файле быть не могут.")
    who = " ".join(str(who or "").split())[:WHO_MAX]
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (WHO_KEY, who))
    cur = conn.execute("INSERT INTO km_file (kind, name, created_at, created_by, status, source, source_name, file_day, summary)"
                       " VALUES (?,?,?,?,?,?,?,?,?)", (ANSWER, "", now, author, DRAFT, data, _clean_name(name), file_day, json.dumps({"who": who})))
    file_id = cur.lastrowid
    conn.commit()
    if layout:
        answer(conn, file_id, layout, today, now, author)
    return file_id


def last_who(conn) -> str:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (WHO_KEY,)).fetchone()
    return row[0] if row else ""


def layout_from(form: dict, sheets: List[str]) -> dict:
    """The columns chosen by hand: the sheet, the row of the header, the columns by number (1 = A) or by letter."""
    from openpyxl.utils import column_index_from_string

    def col(value, need=True):
        value = str(value or "").strip().upper()
        if not value:
            if need:
                raise FileError("Укажите колонки «Наименование» и «Итог / Количество».")
            return 0
        try:
            number = int(value) if value.isdigit() else column_index_from_string(value)
        except ValueError:
            raise FileError("Колонка «%s» не понятна: укажите букву (A, B…) или номер." % value[:5])
        if not 0 < number <= 200:
            raise FileError("Колонка «%s» вне таблицы." % value[:5])
        return number
    sheet = str(form.get("sheet") or "")
    if sheet not in sheets:
        raise FileError("Выберите лист файла.")
    head = str(form.get("head") or "").strip()
    if not (head.isdigit() and 0 < int(head) <= 1000):
        raise FileError("Укажите номер строки заголовков.")
    return {"sheet": sheet, "head": int(head), "name": col(form.get("name")), "stock": col(form.get("stock"), need=False), "qty": col(form.get("qty"))}


def answer(conn, file_id: int, layout: dict, today: date, now: str, author: str) -> None:
    """The answer of a file of MIM kept (a draft or a file not sent: done again with these columns); a file sent is not redone."""
    row = conn.execute("SELECT status, source, source_name, file_day, summary FROM km_file WHERE id = ? AND kind = ?", (file_id, ANSWER)).fetchone()
    if not row:
        raise FileError("Файл не найден.")
    if row[0] == SENT:
        raise FileError("Файл уже отправлен: сначала «Отменить отправку».")
    who = (json.loads(row[4] or "{}") or {}).get("who", "")
    from . import order_points
    names = [p["name"] for p in order_points.list_points(conn)]
    groups, total_row = groups_of(row[1], layout, names)
    if not groups:
        raise FileError("В выбранных колонках нет позиций с количеством: проверьте лист, строку заголовков и колонки.")
    brands = brand_map(conn)
    lines, totals, to_mark = answer_rows(groups, _units(conn, today, row[3], brands), who, brands)
    data = answer_book(row[1], layout, lines, totals, total_row, who)
    day = (row[3] or today.isoformat())
    name = "otvet-mim-%s.xlsx" % day
    summary = {"who": who, "layout": layout, "lines": lines[:3000], "totals": totals}
    conn.execute("UPDATE km_file SET no = COALESCE(no, %s) WHERE id = ?" % NEXT_NO, (file_id,))
    conn.execute("UPDATE km_file SET name = ?, status = ?, data = ?, pieces = ?, write_off = ?, keep = ?, returned = ?, foreign_pcs = ?,"
                 " orders = ?, summary = ? WHERE id = ?",
                 (name, NEW, data, totals.get("pieces", 0), totals.get("sold", 0), totals.get("keep", 0), totals.get("returned", 0),
                  totals.get("left", 0), json.dumps(to_mark), json.dumps(summary, ensure_ascii=False), file_id))
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_ANSWER, json.dumps({"file": file_id, "no": _no(conn, file_id), "pieces": totals.get("pieces", 0), "sold": totals.get("sold", 0),
                                              "keep": totals.get("keep", 0), "left": totals.get("left", 0), "orders": len(to_mark)})))
    conn.commit()


_META = ("id", "kind", "name", "created_at", "created_by", "status", "source_name", "file_day", "pieces", "write_off", "keep", "returned",
         "foreign_pcs", "orders", "summary", "sent_at", "sent_by", "mark_day", "marked", "undone_at", "undone_by", "deleted_at", "deleted_by", "no")


def _meta(row) -> dict:
    f = dict(zip(_META, row))
    for field, empty in (("orders", []), ("summary", {}), ("marked", [])):
        try:
            f[field] = json.loads(f[field] or "") if f[field] else empty
        except ValueError:
            f[field] = empty
    f["title"] = title(f)
    f["status_name"] = STATUS_NAMES.get(f["status"], f["status"])
    return f


def title(f: dict) -> str:
    """«№3 · На списание 08.12.2026»; a draft (no № yet) — without it."""
    if f["kind"] == EDITED:
        parent = (f.get("summary") or {}).get("parent_no")
        what = "Исправленный ответ%s %s" % (" к файлу №%s" % parent if parent else "", _ru(f["file_day"] or f["created_at"]))
    else:
        what = "На списание %s" % _ru(f["created_at"]) if f["kind"] == OURS else "Ответ на MIM %s" % _ru(f["file_day"] or f["created_at"])
    return "№%d · %s" % (f["no"], what) if f.get("no") else what


def _no(conn, file_id) -> Optional[int]:
    row = conn.execute("SELECT no FROM km_file WHERE id = ?", (int(file_id),)).fetchone()
    return row[0] if row else None


def by_number(files: List[dict]) -> List[dict]:
    """The files in the order of their № (№1 first); drafts (no № yet) after them."""
    return sorted(files, key=lambda f: (f.get("no") is None, f.get("no") or 0, f["id"]))


def numbers(conn) -> Dict[int, int]:
    """file id → its seen №."""
    return {r[0]: r[1] for r in conn.execute("SELECT id, no FROM km_file WHERE no IS NOT NULL")}


def _ru(stamp) -> str:
    s = str(stamp or "")[:10]
    return "%s.%s.%s" % (s[8:10], s[5:7], s[:4]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else s


def list_files(conn, limit: int = 200) -> List[dict]:
    return [_meta(r) for r in conn.execute("SELECT %s FROM km_file ORDER BY id DESC LIMIT ?" % ", ".join(_META), (limit,))]


def get_file(conn, file_id: int) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM km_file WHERE id = ?" % ", ".join(_META), (int(file_id),)).fetchone()
    return _meta(row) if row else None


def file_data(conn, file_id: int, source: bool = False) -> Optional[Tuple[str, bytes]]:
    row = conn.execute("SELECT name, source_name, data, source FROM km_file WHERE id = ?", (int(file_id),)).fetchone()
    if not row:
        return None
    name, data = (row[1], row[3]) if source else (row[0], row[2])
    return (name or "file.xlsx", bytes(data)) if data else None


OLD_RULE = "Ответ собран по старому правилу — загрузите файл MIM заново («Файлы» → «Загрузить файл MIM»), этот удалите."
REPLACED = "Этот ответ заменён исправленным ответом: отмечайте по нему (или удалите исправленный ответ)."
CHANGED = "Ответ изменился после предпросмотра — проверьте ещё раз и нажмите «Отправил»."


def old_rule(f: dict) -> bool:
    """An answer made before the final rule of «Отправил» (2026-12-08): its lines have no `mismatch`, its orders are «every sale of the
    position» — never marked as they are."""
    lines = (f.get("summary") or {}).get("lines") or []
    return f["kind"] == ANSWER and any("mismatch" not in line for line in lines)


def version(f: dict) -> str:
    """The version of the orders a file gives as «Списать»: the preview passes it, «Подтвердить» must bring the same."""
    import hashlib
    return hashlib.sha256(json.dumps(sorted(int(o["id"]) for o in f["orders"])).encode()).hexdigest()[:16]


def send_preview(conn, file_id: int, today: date, now: str = "", author: str = "") -> dict:
    """«было → станет» of «Отправил»: `mark` — the lines of the orders that get the mark (№ MIM, positions, pieces), `kept` — marked
    before (their date stays), `skip` — not sold any more, `mismatch` — the lines «Списать» not marked (нужно N, найдено K), `version`.
    An answer of the old rule is made again by its columns from the file of MIM kept (the same as a new upload); without that file —
    refused (OLD_RULE)."""
    f = get_file(conn, file_id)
    if f and old_rule(f):
        layout = (f["summary"] or {}).get("layout")
        if not layout or file_data(conn, file_id, source=True) is None:
            raise FileError(OLD_RULE)
        answer(conn, file_id, layout, today, now or today.isoformat(), author or "система")
        f = get_file(conn, file_id)
    plan = km_mark.preview_ids(conn, [o["id"] for o in f["orders"]]) if f and f["orders"] else {"mark": [], "kept": [], "skip": []}
    lines = km_queue._lines(conn, [o["id"] for o in plan["mark"]], today)
    return {"file": f, "mark": [lines[o["id"]] for o in plan["mark"] if o["id"] in lines], "kept": plan["kept"], "skip": plan["skip"],
            "mismatch": ((f or {}).get("summary") or {}).get("totals", {}).get("mismatch") or [], "version": version(f) if f else ""}


def send(conn, file_id: int, day: str, now: str, author: str, seen: Optional[str] = None) -> dict:
    """«Отправил»: the file is marked sent and the orders it gives as «Списать» get the mark of the day (km_mark.apply: only the sold ones
    with the mark empty, a sale by the point from «На ОТХ» with the client's row); the ids it marked are kept with the file — one
    transaction. A second press (or a file sent meanwhile): nothing. Each mark is kept with the record it wrote in the order's journal."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute("UPDATE km_file SET status = ?, sent_at = ?, sent_by = ?, mark_day = ?, marked = '[]', undone_at = '', undone_by = ''"
                           " WHERE id = ? AND status = ?", (SENT, now, author, day, int(file_id), NEW))
        if cur.rowcount != 1:
            conn.rollback()
            f = get_file(conn, file_id)
            raise FileError("Файл уже отмечен отправленным." if f and f["status"] == SENT else "Этот файл отправить нельзя.")
        f = get_file(conn, file_id)
        if f["summary"].get("replaced_by"):
            conn.rollback()
            raise FileError(REPLACED)
        if old_rule(f):
            conn.rollback()
            raise FileError(OLD_RULE)
        if seen is not None and seen != version(f):
            conn.rollback()
            raise FileError(CHANGED)
        marked: List[int] = []
        plan = km_mark.preview_ids(conn, [o["id"] for o in f["orders"]]) if f["orders"] else {"mark": [], "kept": [], "skip": []}
        want = [o["id"] for o in plan["mark"]]
        if want:
            km_mark.apply(conn, want, day, now, author, event=SENT_EVENT % f["title"], commit=False, out=marked)
        conn.execute("UPDATE km_file SET marked = ? WHERE id = ?",
                     (json.dumps([[i, day, _last_mark_event(conn, i)] for i in marked]), int(file_id)))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_SENT, json.dumps({"file": int(file_id), "no": _no(conn, file_id), "marked": len(marked), "orders": len(f["orders"])})))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    # the counts of the plan, not of f["orders"]: a sale by the point from «На ОТХ» marks the client's order (its row of the sheet) too
    return {"marked": len(marked), "orders": len(f["orders"]), "kept": len(plan["kept"]), "unsold": len(plan.get("skip") or [])}


def unsend(conn, file_id: int, now: str, author: str) -> dict:
    """«Отменить отправку»: the file is «не отправлен» again and the marks THIS sending put are taken off — only where the date is still
    the one it put; a mark set before, by hand or by another file is never touched. An order this file marked that another file sent
    still gives as «Списать» keeps its mark: it passes to that file (its own «Отменить отправку» takes it off). Only where the last
    record of the mark in the order's journal is the one this sending wrote: a mark taken off and set again by hand stays. The file is
    read and changed in one IMMEDIATE transaction (a second press waits and then finds nothing to undo)."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        f = get_file(conn, file_id)
        cur = conn.execute("UPDATE km_file SET status = ?, marked = '[]', undone_at = ?, undone_by = ? WHERE id = ? AND status = ?",
                           (NEW, now, author, int(file_id), SENT))
        if not f or cur.rowcount != 1:
            conn.rollback()
            raise FileError("Файл не отмечен отправленным: отменять нечего.")
        others = [o for o in list_files(conn, limit=1000) if o["status"] == SENT and o["id"] != f["id"]]
        removed, kept, passed = [], 0, 0
        for pair in f["marked"]:
            try:
                card_id, day, event = int(pair[0]), str(pair[1]), int(pair[2])
            except (TypeError, ValueError, IndexError):
                continue
            heir = next((o for o in others if card_id in {int(x["id"]) for x in o["orders"]}), None)
            if heir:
                conn.execute("UPDATE km_file SET marked = ? WHERE id = ?", (json.dumps(heir["marked"] + [[card_id, day, event]]), heir["id"]))
                heir["marked"] = heir["marked"] + [[card_id, day, event]]
                passed += 1
                continue
            if _last_mark_event(conn, card_id) != event:
                kept += 1
                continue
            done = conn.execute("UPDATE order_card SET codes_written_off_at = '', updated_at = ? WHERE id = ? AND codes_written_off_at = ?",
                                (now, card_id, day))
            if done.rowcount == 1:
                add_event(conn, card_id, now, author, "field", UNSENT_EVENT % f["title"])
                removed.append(card_id)
            else:
                kept += 1
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_UNSENT, json.dumps({"file": f["id"], "no": _no(conn, f["id"]), "removed": len(removed), "kept": kept + passed, "orders": removed[:200]})))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"removed": len(removed), "kept": kept, "passed": passed}


DRAFT_DAYS = 7          # a draft (the columns never chosen) keeps its file of MIM this long
SOURCE_DAYS = 90        # an answer sent or undone keeps the file of MIM this long; the record and our answer stay


def purge(conn, today: date) -> int:
    """The files of MIM no more needed (the review of 2026-12-07): of a draft older than DRAFT_DAYS, of an answer sent or undone older
    than SOURCE_DAYS. Only the file itself is emptied, never the record of the history. Opening the section does it."""
    from datetime import timedelta
    draft = (today - timedelta(days=DRAFT_DAYS)).isoformat()
    old = (today - timedelta(days=SOURCE_DAYS)).isoformat()
    cur = conn.execute("UPDATE km_file SET source = x'' WHERE length(source) > 0 AND ((status = ? AND created_at < ?)"
                       " OR ((status = ? OR undone_at != '') AND created_at < ?))", (DRAFT, draft, SENT, old))
    conn.commit()
    return cur.rowcount


def history(conn) -> List[dict]:
    """«История»: a round a file (the drafts not; a deleted file stays with who and when deleted), the newest first."""
    out = []
    for f in list_files(conn, limit=500):
        if f["status"] == DRAFT:
            continue
        if f["status"] == DELETED:
            marks = "удалён %s (%s)" % (_ru(f["deleted_at"]), f["deleted_by"] or "—")
        elif f["status"] == SENT:
            marks = "отмечено %d" % len(f["marked"]) if f["marked"] else "отметок нет"
        else:
            marks = "отправка отменена %s" % _ru(f["undone_at"]) if f["undone_at"] else "ждут отметки"
        what = {OURS: "Файл на списание", EDITED: "Исправленный ответ"}.get(f["kind"]) or "Ответ на файл MIM %s" % _ru(f["file_day"])
        out.append(dict(f, what=what, how="авто" if f["created_by"] == AUTO else "вручную",
                        when=f["deleted_at"] or f["sent_at"] or f["created_at"], who=f["deleted_by"] or f["sent_by"] or f["created_by"], marks=marks,
                        deleted=f["status"] == DELETED))
    return out


def delete(conn, file_id: int, now: str, author: str) -> dict:
    """«Удалить» (the owner 2026-12-08): a file not sent (a draft, «не отправлен», a sending undone) — its files are emptied, the record
    stays in «История» with who and when. A file sent is refused: first «Отменить отправку» (it takes off the marks), then delete."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        f = get_file(conn, file_id)
        cur = conn.execute("UPDATE km_file SET status = ?, deleted_at = ?, deleted_by = ?, data = x'', source = x'' WHERE id = ? AND status IN (?, ?)",
                           (DELETED, now, author, int(file_id), DRAFT, NEW))
        if not f or cur.rowcount != 1:
            conn.rollback()
            if f and f["status"] == SENT:
                raise FileError("Файл отправлен: сначала «Отменить отправку» (отметки снимутся), потом удалите.")
            raise FileError("Файл уже удалён." if f and f["status"] == DELETED else "Файл не найден.")
        parent = (f.get("summary") or {}).get("parent") if f["kind"] == EDITED else None
        p = get_file(conn, parent) if parent else None
        if p and p["summary"].get("replaced_by") == int(file_id):          # the corrected answer gone: the file №N is waiting again
            conn.execute("UPDATE km_file SET summary = ? WHERE id = ?",
                         (json.dumps({k: v for k, v in p["summary"].items() if k != "replaced_by"}, ensure_ascii=False), parent))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, ACTION_DELETE, json.dumps({"file": int(file_id), "no": f.get("no"), "kind": f["kind"], "status": f["status"]})))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return f


def _signature(f: dict) -> set:
    """The positions of an answer as (name, warehouse, qty): two files of MIM with the same rows give the same set."""
    out = set()
    for line in (f["summary"] or {}).get("lines") or []:
        for by in line.get("by") or []:
            if len(by) >= 3:
                out.add((line.get("name", ""), by[0], by[2]))
    return out


def repeats(files: List[dict]) -> Dict[int, int]:
    """file → the earlier answer it repeats (the owner 2026-12-08): the same day of the file of MIM and its positions the same as that
    file's or a part of them (a list of a week later with the same stock is no repeat). Only
    a hint: the panel offers «Удалить», never deletes by itself. Drafts and deleted files compare with nothing."""
    answers = sorted((f for f in files if f["kind"] == ANSWER and f["status"] in (NEW, SENT)), key=lambda f: f["id"])
    sigs = {f["id"]: _signature(f) for f in answers}
    out: Dict[int, int] = {}
    for i, f in enumerate(answers):
        mine = sigs[f["id"]]
        if not mine:
            continue
        earlier = [e for e in answers[:i] if e["file_day"] == f["file_day"] and sigs[e["id"]] and mine <= sigs[e["id"]]]
        if earlier:
            out[f["id"]] = earlier[-1]["id"]
    return out


def marks_of(conn, ids) -> Dict[int, str]:
    """order → the day of its mark «Списание» (only the marked ones), one query a chunk."""
    want = sorted({int(i) for i in ids})
    out: Dict[int, str] = {}
    for part in range(0, len(want), 500):
        chunk = want[part:part + 500]
        out.update((r[0], r[1]) for r in conn.execute("SELECT id, codes_written_off_at FROM order_card WHERE codes_written_off_at != ''"
                                                       " AND id IN (%s)" % ",".join("?" * len(chunk)), chunk))
    return out
