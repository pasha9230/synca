"""«Аналитика → Финансы → Расчёт по файлу» (the owner 2026-11-30, ТЗ п.6): a count over the rows of an export of the Google table «Заказы»
(.xlsx) the person chose by hand. Read only: nothing is written to the orders nor to the table; the file itself is never kept — only a
saved count (finance_file_calc) keeps the rows it took, without the phone.

The columns are found by their headers as the panel writes them (order_sheet.COLUMNS, the hidden «tires_id»); the sheet «Заказы», else the
first one. A row is a position: its stage (by the name of a stage of the panel), «Реализация» (Р, Б, Н, О), the point («ПВЗ»), the account.

The count (`calculate`):
- the turnover, the purchase, the gross profit and the margin — of the rows sold («Выполнено», «Отправлен в ТК»): the money came in;
- per account of Avito and per point: the turnover, the profit, the tyres sold;
- what each point is owed for the issue, by the rule of the points' income (order_report): point_fee (the office's rate of the point on the
  row's «Дата счета», never a number here) for every tyre at the end of the chain — sold, shipped to another city, given back to the supplier
  («На возврат», «Вернули поставщику»); «О» (cancelled before the tyres came) — 0; tyres lying at the point or on «На ОТХ» — «к начислению»,
  not owed yet; anything the row cannot tell for sure (a «Отмена» with «Н» or nothing, a stage the panel does not know, no point, no day) —
  «не определено», never guessed;
- the bonuses (a handed-over client, a sale from «На ОТХ» by the point) and the KPI — for the rows dated from order_report.BONUS_FROM only,
  by order_report.fee_parts / kpi_cycles, when the row's «tires_id» names an order of the panel (who handed the client over and who sold
  are not in the table); otherwise «не определено»;
- the yield by «Условия расчёта» of the rows sold (`terms_yield`, calc_terms.expected_margin on the row's «Дата счета»);
- the extra costs typed into the count and, when ticked, the expenses of «Расходы» of the period (finance.list_expenses) — except the
  article «Выплата точкам»: the points are counted above, never twice;
- the result: the gross profit − the points' fees − the costs."""
from __future__ import annotations

import io
import json
import math
import re
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

from . import finance, order_report, orders
from .amounts import parse_amount

SHEET = "Заказы"
MAX_ROWS = 10000                 # a sheet of a season is a few thousand rows; the rows ride back in the form (routes_finance_file.BODY_MAX)
MAX_TEXT = 200
MAX_TITLE = 120
MAX_EXTRA = 30                   # extra costs typed into one count
PAYOUT_ARTICLE = "Выплата точкам"   # finance.DEFAULT_ARTICLES: counted by the rule here, never again from «Расходы»
# the field → the header the panel writes (order_sheet.COLUMNS) and the hidden column of the script; «Телефон» is never read
HEADERS = {"day": "Дата счета", "mim": "№ заказа MIM", "code": "Артикул", "name": "Наименование", "qty": "Кол-во",
           "price_mim": "Цена MIM", "sum_mim": "Сумма MIM", "price_sale": "Цена продажи", "sum_sale": "Сумма продажи", "client": "Имя",
           "point": "ПВЗ", "stage": "Этап", "real": "Реализация", "account": "Аккаунт", "mark": "tires_id"}
NEEDED = ("day", "qty", "sum_sale", "stage")
TEXTS = ("mim", "code", "name", "client", "point", "stage", "real", "account", "mark")
MARK = re.compile(r"^tires:(\d+):(\d+)(?::2)?$")
SOLD, RETURNED, WAITING, CANCELLED, NOT_CAME, UNKNOWN = "sold", "returned", "waiting", "cancelled", "not_came", "unknown"
STATES = {SOLD: "продано", RETURNED: "возврат поставщику", WAITING: "к начислению (шины на точке / на ОТХ)",
          CANCELLED: "отмена до приезда (О)", NOT_CAME: "шины ещё не приехали", UNKNOWN: "не определено"}
BY_CODE = {"done": SOLD, orders.SHIPPED: SOLD, "return": RETURNED, orders.RETURN_GIVEN: RETURNED, "at_point": WAITING, "oth": WAITING,
           orders.RETURN_AGREE: WAITING, "new": NOT_CAME, "talk": NOT_CAME, "wait": NOT_CAME, "placed": NOT_CAME, "moving": NOT_CAME,
           orders.FROM_POINT[0]: NOT_CAME}


class FileError(ValueError):
    """The file or the form cannot be counted; the text says why."""


# ---- the file ---------------------------------------------------------------------------------------------------------------------------

def _norm(text) -> str:
    return " ".join(str(text or "").replace("ё", "е").replace("Ё", "Е").lower().replace("№", "№ ").split()).rstrip(":")


WANTED = {_norm(h): f for f, h in HEADERS.items()}


def _day(value) -> str:
    """A day of a cell: a date, an Excel number, «23.10.2026», «2026-10-23» (with a time or not); '' — none."""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 30000 < value < 80000:                                       # an Excel serial day (1982 … 2119)
            return (date(1899, 12, 30) + timedelta(days=int(value))).isoformat()
        return ""
    text = str(value or "").strip()
    found = re.match(r"^(\d{1,2})[./](\d{1,2})[./](\d{4})", text) or None
    try:
        if found:
            return date(int(found.group(3)), int(found.group(2)), int(found.group(1))).isoformat()
        found = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
        if found:
            return date(int(found.group(1)), int(found.group(2)), int(found.group(3))).isoformat()
    except ValueError:
        return ""
    return ""


def _num(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        try:
            number = parse_amount(value)
        except ValueError:
            return None
    return number if math.isfinite(number) and abs(number) < 1e12 else None


def _text(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").split())[:MAX_TEXT]


def _sheet(book):
    for ws in book.worksheets:
        if ws.title.strip().lower() == SHEET.lower():
            return ws
    return book.worksheets[0]


def read_xlsx(data: bytes) -> dict:
    """{"sheet", "rows": [row (clean_row)], "missing": [headers not found among NEEDED]} of an export; FileError when it is no table."""
    try:
        import openpyxl
    except ImportError:                                                 # pragma: no cover - a dependency of the project
        raise FileError("На сервере нет библиотеки openpyxl: файл не прочитать.")
    from .km_files import TABLE_UNZIP_MAX, unzip_too_big
    if unzip_too_big(data, TABLE_UNZIP_MAX):                                    # before openpyxl (audit 2026-12-23)
        raise FileError("Файл распаковывается больше чем в 400 МБ: это не таблица выгрузки, файл не принят.")
    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:                                                   # zipfile, xml, openpyxl errors: not a table of Excel
        raise FileError("Не удалось прочитать файл: нужен .xlsx (Google Таблицы → Файл → Скачать → Microsoft Excel).")
    try:
        ws = _sheet(book)
        cells = ws.iter_rows(values_only=True)
        columns: Dict[str, int] = {}
        for _ in range(20):                                             # the header: the first row of the first 20 with «Этап» and «Кол-во»
            head = next(cells, None)
            if head is None:
                break
            found = {WANTED[_norm(v)]: i for i, v in enumerate(head) if _norm(v) in WANTED}
            if "stage" in found and "qty" in found:
                columns = found
                break
        if not columns:
            raise FileError("На листе «%s» не найдена строка заголовков (нужны хотя бы «Этап» и «Кол-во»)." % ws.title)
        missing = [HEADERS[f] for f in NEEDED if f not in columns]
        rows: List[dict] = []
        for number, values in enumerate(cells, start=2):
            if not values or all(v is None or str(v).strip() == "" for v in values):
                continue
            raw = {f: (values[i] if i < len(values) else None) for f, i in columns.items()}
            if not any(raw.get(f) not in (None, "") for f in ("code", "qty", "mim", "mark")):
                continue                                                # a line of totals or notes, no position
            if len(rows) >= MAX_ROWS:
                raise FileError("В файле больше %d строк: выгрузите часть таблицы." % MAX_ROWS)
            rows.append(clean_row(dict(raw, i=len(rows) + 1, line=number)))
        return {"sheet": ws.title, "rows": rows, "missing": missing}
    finally:
        book.close()


def clean_row(raw: dict) -> dict:
    """One row as the count takes it, from a cell of the file or from the form (never trusted): the types fixed, the texts cut. «Сумма»
    missing — the price × the quantity."""
    row = {f: _text(raw.get(f)) for f in TEXTS}
    row["i"] = int(_num(raw.get("i")) or 0)
    row["line"] = int(_num(raw.get("line")) or 0)
    row["day"] = _day(raw.get("day"))
    qty = _num(raw.get("qty"))
    row["qty"] = int(qty) if qty is not None and qty == int(qty) and 0 <= qty <= 10000 else None
    for total, price in (("sum_mim", "price_mim"), ("sum_sale", "price_sale")):
        value = _num(raw.get(total))
        if value is None and row["qty"] is not None and _num(raw.get(price)) is not None:
            value = _num(raw.get(price)) * row["qty"]
        row[total] = round(value, 2) if value is not None and abs(value) < 1e9 else None
    row["real"] = row["real"].upper()[:1] if row["real"] else ""
    return row


def rows_from_form(text: str) -> List[dict]:
    try:
        data = json.loads(text or "[]")
    except ValueError:
        raise FileError("Данные файла повреждены: загрузите файл заново.")
    if not isinstance(data, list) or len(data) > MAX_ROWS or not all(isinstance(r, dict) for r in data):
        raise FileError("Данные файла повреждены: загрузите файл заново.")
    return [clean_row(r) for r in data]


def rows_json(rows: List[dict]) -> str:
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


# ---- the rows ---------------------------------------------------------------------------------------------------------------------------

def stage_codes(conn) -> Dict[str, Optional[str]]:
    """The name of a stage (as the table holds it) → its code: the panel's stages now, their default and old names."""
    out: Dict[str, Optional[str]] = {}
    for code, name, *_ in orders.DEFAULT_STAGES + (orders.FROM_POINT,):
        out[_norm(name)] = code
    for code, name in orders.OLD_NAMES_2026_11_03.items():
        out.setdefault(_norm(name), code)
    for s in orders.all_stages(conn):
        out[_norm(s["name"])] = s["code"] or None
    return out


def state_of(row: dict, codes: Dict[str, Optional[str]]) -> str:
    """Where the chain of the row's tyres is (STATES), by its stage and «Реализация» only."""
    name = _norm(row["stage"])
    if name not in codes:
        return UNKNOWN
    code = codes[name]
    if code == "cancel":
        return CANCELLED if row["real"] == "О" else UNKNOWN            # «Н»: came or refused — paid or lying on «На ОТХ»: the table cannot tell
    return BY_CODE.get(code, UNKNOWN)


def problems(row: dict, codes: Dict[str, Optional[str]]) -> List[str]:
    found = []
    if _norm(row["stage"]) not in codes:
        found.append("неизвестный этап" if row["stage"] else "нет этапа")
    if row["sum_sale"] is None:
        found.append("нет суммы продажи")
    if row["sum_mim"] is None:
        found.append("нет суммы MIM")
    if not row["day"]:
        found.append("нет даты счёта")
    if row["qty"] is None:
        found.append("нет количества")
    return found


def preview(conn, rows: List[dict]) -> List[dict]:
    codes = stage_codes(conn)
    return [dict(r, state=state_of(r, codes), state_name=STATES[state_of(r, codes)], problems=problems(r, codes)) for r in rows]


def pick(rows: List[dict], chosen: Iterable, start: str = "", end: str = "") -> List[dict]:
    """The rows ticked (by «i») within the period of «Дата счета» (a row without a day is out of any period)."""
    ids = {int(c) for c in chosen if str(c).isdigit()}
    out = []
    for r in rows:
        if r["i"] not in ids:
            continue
        if (start or end) and (not r["day"] or (start and r["day"] < start) or (end and r["day"] > end)):
            continue
        out.append(r)
    return out


def period(start, end) -> tuple:
    """(start, end) of «Дата счета» from the form: each one a day or '' (open); swapped when reversed."""
    out = []
    for value in (start, end):
        text = str(value or "").strip()
        if not text:
            out.append("")
            continue
        try:
            out.append(finance.check_day(text))
        except finance.FinanceError:
            raise FileError("Период: дата в формате ГГГГ-ММ-ДД.")
    if out[0] and out[1] and out[0] > out[1]:
        out.reverse()
    return out[0], out[1]


def _order_of(row: dict) -> Optional[int]:
    found = MARK.match(row["mark"] or "")
    return int(found.group(1)) if found else None


def _order_key(row: dict) -> str:
    order_id = _order_of(row)
    if order_id is not None:
        return "o%d" % order_id
    return "m" + row["mim"] if row["mim"] else "r%d" % row["i"]


def extra_costs(articles: Iterable, amounts: Iterable) -> List[dict]:
    """The extra costs typed into the count: [{article, amount}]; an empty line is skipped, a half-filled one refused."""
    out = []
    for article, amount in zip(list(articles), list(amounts)):
        if not str(article or "").strip() and not str(amount or "").strip():
            continue
        try:
            out.append({"article": finance.check_article(article), "amount": finance.check_amount(amount)})
        except finance.FinanceError as err:
            raise FileError("Допрасход: %s" % err)
    if len(out) > MAX_EXTRA:
        raise FileError("Допрасходов не больше %d." % MAX_EXTRA)
    return out


# ---- the count --------------------------------------------------------------------------------------------------------------------------

def _positions(conn, rows: List[dict]) -> Dict[int, tuple]:
    """Row (its «i») → (brand_key, season, diameter) of the position: the order's position its «tires_id» names, else a position of an
    order of the panel with the same «Артикул» (the latest), else the supplier's card of that code (catalog_item). Not found: left out.
    One query a kind for the whole file (a file holds hundreds of codes)."""
    items: Dict[int, tuple] = {}
    marks = {}
    for r in rows:
        found = MARK.match(r["mark"] or "")
        if found:
            marks[r["i"]] = (int(found.group(1)), int(found.group(2)))
    ids = sorted({m[1] for m in marks.values()})
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for row in conn.execute("SELECT id, order_id, brand_key, season, diameter FROM order_item WHERE id IN (%s)" % ",".join("?" * len(part)), part):
            items[row[0]] = (row[1],) + tuple(row[2:])
    out: Dict[int, tuple] = {}
    for i, (order_id, item_id) in marks.items():
        got = items.get(item_id)
        if got and got[0] == order_id and got[1]:
            out[i] = got[1:]
    codes = sorted({(r["code"] or "").strip() for r in rows if r["i"] not in out} - {""})
    by_code: Dict[str, tuple] = {}
    for i in range(0, len(codes), 500):
        part = codes[i:i + 500]
        for code, brand, season, diameter in conn.execute("SELECT code, brand_key, season, diameter FROM order_item WHERE code IN (%s) "
                                                          "AND brand_key != '' ORDER BY id" % ",".join("?" * len(part)), part):
            by_code[code] = (brand, season, diameter)                    # the latest wins
    rest = [c for c in codes if c not in by_code]
    if rest:
        try:
            for i in range(0, len(rest), 500):
                part = rest[i:i + 500]
                for (data,) in conn.execute("SELECT data FROM catalog_item WHERE json_extract(data, '$.code') IN (%s)"
                                            % ",".join("?" * len(part)), part):
                    card = json.loads(data)
                    if card.get("brand_key") and str(card.get("code")) not in by_code:
                        by_code[str(card["code"])] = (card["brand_key"], card.get("season"), card.get("diameter"))
        except Exception:                                                # no JSON in this sqlite, a broken card: not found
            pass
    for r in rows:
        if r["i"] not in out and by_code.get((r["code"] or "").strip()):
            out[r["i"]] = by_code[(r["code"] or "").strip()]
    return out


def terms_yield(conn, rows: List[dict], codes: Optional[Dict[str, Optional[str]]] = None) -> Optional[dict]:
    """The yield by «Условия расчёта» of the rows sold (calc_terms.expected_margin: the purchase MIM × (supplier % + «ЁЖ» %), the term in
    force on the row's «Дата счета» — the day the order's line takes too): {"margin", "pct" (of the purchase counted), "counted",
    "missing" (sold rows with no term or no position known)}; None without a single row counted (no value, not 0)."""
    from . import calc_terms
    codes = codes if codes is not None else stage_codes(conn)
    sold = [r for r in rows if state_of(r, codes) == SOLD and r["qty"] and r["sum_mim"] and r["day"]]
    if not sold:
        return None
    terms, pricing = calc_terms.list_terms(conn), calc_terms.pricing_of(conn)       # bonus or discount brand: calc_terms.counted
    found = _positions(conn, sold)
    margin = purchase = 0.0
    counted = missing = 0
    for r in sold:
        pos = found.get(r["i"])
        one = calc_terms.expected_margin({"supplier_price": r["sum_mim"] / r["qty"], "qty": r["qty"], "brand_key": pos[0], "season": pos[1],
                                          "diameter": pos[2]}, terms, r["day"], pricing) if pos else None
        if one is None:
            missing += 1
            continue
        counted += 1
        margin += one["margin"]
        purchase += one["purchase"]
    if not counted:
        return None
    return {"margin": round(margin, 2), "pct": round(100.0 * margin / purchase, 1) if purchase else 0.0, "counted": counted, "missing": missing}


def _pct(part: float, whole: float) -> Optional[float]:
    return round(part * 100.0 / whole, 1) if whole else None


def _add(table: dict, key: str, **values) -> None:
    got = table.setdefault(key, {"name": key})
    for k, v in values.items():
        got[k] = round(got.get(k, 0) + v, 2)


def _points(conn) -> Dict[str, int]:
    return {_norm(name): pid for pid, name in conn.execute("SELECT id, name FROM point")}


def payouts(conn, rows: List[dict], codes: Dict[str, Optional[str]]) -> dict:
    """What the points are owed for `rows` by the rule of order_report (see the module): {"points": [{name, issue, issue_pieces, handoff,
    oth, kpi, total, waiting_pieces, unknown}], "total", "unknown_rows", "bonus_unknown", "kpi_note"}."""
    rates = order_report.list_rates(conn)
    by_point = order_report._by_point(order_report.list_point_rates(conn))
    ids = _points(conn)
    names = {pid: name for pid, name in conn.execute("SELECT id, name FROM point")}
    out: Dict[str, dict] = {}

    def line(name: str) -> dict:
        return out.setdefault(name, {"name": name, "issue": 0.0, "issue_pieces": 0, "handoff": 0.0, "oth": 0.0, "kpi": 0.0,
                                     "waiting_pieces": 0, "unknown": 0, "bonus_unknown": 0})
    def own(text: str) -> str:
        """The line of a point: its name in the panel when the «ПВЗ» of the file is one (any case), else the text of the file."""
        pid = ids.get(_norm(text))
        return names[pid] if pid is not None else text
    unknown_rows, bonus_unknown = 0, 0
    groups: Dict[tuple, dict] = {}                                       # (point, order) → the rows of one end of a chain
    for r in rows:
        state = state_of(r, codes)
        point = own(r["point"]) if r["point"] else ""
        if state == WAITING and point:
            line(point)["waiting_pieces"] += r["qty"] or 0
        if state not in (SOLD, RETURNED):
            if state == UNKNOWN:
                unknown_rows += 1
                if point:
                    line(point)["unknown"] += 1
            continue
        if not point or not r["day"] or r["qty"] is None:
            unknown_rows += 1
            if point:
                line(point)["unknown"] += 1
            continue
        if state == RETURNED and r["day"] < order_report.POINT_FEE_PER_TYRE_FROM:
            continue                                                     # given back before 23.10: settled with the points (order_report.build)
        got = groups.setdefault((point, _order_key(r), state), {"point": point, "day": r["day"], "pieces": 0, "order": _order_of(r),
                                                                "state": state, "rows": 0})
        got["day"] = min(got["day"], r["day"])
        got["pieces"] += r["qty"]
        got["rows"] += 1
    marked = {g["order"] for g in groups.values() if g["order"] is not None and g["day"] >= order_report.BONUS_FROM}
    known = {r[0] for r in conn.execute("SELECT id FROM order_card WHERE id IN (%s)" % ",".join("?" * len(marked)), sorted(marked))} \
        if marked else set()
    handed = order_report.handed_points(conn)[0] if known else {}
    oth_sold = order_report.oth_sold_orders(conn, known) if known else set()
    whole, taken = order_report.oth_pieces(conn, known) if known else (set(), {})
    kpi: Dict[tuple, dict] = {}                                          # (point id, month) → {orders, tyres}
    for g in groups.values():
        pid = ids.get(_norm(g["point"]))
        key = ("id", pid) if pid is not None else ("name", g["point"])
        mine = line(g["point"])
        bonus_day = g["day"] >= order_report.BONUS_FROM and g["state"] == SOLD
        if bonus_day and g["order"] in known:
            parts = order_report.fee_parts(rates, by_point, key, g["day"], g["pieces"], g["order"] in handed, handed.get(g["order"]),
                                           g["order"] in oth_sold, order_report.from_oth(g["order"], key, g["pieces"], whole, taken))
            mine["issue"] = round(mine["issue"] + parts["issue"], 2)
            mine["issue_pieces"] += parts["issue_pieces"]
            mine["oth"] = round(mine["oth"] + parts["oth"], 2)
            if parts["handoff_to"] is not None and parts["handoff"]:
                to = parts["handoff_to"]
                theirs = line(names.get(to[1], g["point"]) if to[0] == "id" else to[1])
                theirs["handoff"] = round(theirs["handoff"] + parts["handoff"], 2)
            to = handed.get(g["order"])
            if g["order"] in handed and to is not None:
                month = kpi.setdefault((to[1], g["day"][:7]), {"orders": 0, "tyres": 0})
                month["orders"] += 1
                month["tyres"] += g["pieces"]
            continue
        fee, pieces = order_report.issue_fee(rates, by_point, key, g["day"], g["pieces"])
        mine["issue"] = round(mine["issue"] + fee, 2)
        mine["issue_pieces"] += pieces
        if bonus_day:                                                    # the table cannot tell who handed the client or who sold
            mine["bonus_unknown"] += g["rows"]
            bonus_unknown += g["rows"]
    for (pid, month), count in kpi.items():
        first = month + "-01"
        if first < order_report.KPI_FROM:
            continue
        key = ("id", pid)
        cycles = order_report.kpi_cycles(count["orders"], count["tyres"], int(order_report.rate_for(rates, by_point, key, "kpi_orders", first)),
                                          int(order_report.rate_for(rates, by_point, key, "kpi_tyres", first)))
        if cycles:
            mine = line(names.get(pid, "точка №%d" % pid))
            mine["kpi"] = round(mine["kpi"] + cycles * order_report.rate_for(rates, by_point, key, "kpi_bonus", first), 2)
    for got in out.values():
        got["total"] = round(got["issue"] + got["handoff"] + got["oth"] + got["kpi"], 2)
    points = sorted(out.values(), key=lambda p: (-p["total"], p["name"]))
    return {"points": points, "total": round(sum(p["total"] for p in points), 2), "unknown_rows": unknown_rows,
            "bonus_unknown": bonus_unknown}


def calculate(conn, rows: List[dict], start: str, end: str, extra: List[dict], with_expenses: bool) -> dict:
    """The count of the chosen `rows` (see the module). Every sum in rubles, rounded to kopecks; a share in % or None (nothing to divide)."""
    codes = stage_codes(conn)
    days = sorted(r["day"] for r in rows if r["day"])
    start = start or (days[0] if days else "")
    end = end or (days[-1] if days else "")
    revenue = purchase = in_work = 0.0
    pieces = 0
    accounts: Dict[str, dict] = {}
    by_point: Dict[str, dict] = {}
    sold_orders, all_orders, cancelled, refused = set(), set(), set(), set()
    flagged = 0
    for r in rows:
        key = _order_key(r)
        all_orders.add(key)
        if r["real"] == "О":
            cancelled.add(key)
        elif r["real"] == "Н":
            refused.add(key)
        if problems(r, codes):
            flagged += 1
        state = state_of(r, codes)
        if state != SOLD:
            if state in (WAITING, NOT_CAME):
                in_work += r["sum_sale"] or 0.0
            continue
        sale, cost, qty = r["sum_sale"] or 0.0, r["sum_mim"] or 0.0, r["qty"] or 0
        revenue += sale
        purchase += cost
        pieces += qty
        sold_orders.add(key)
        _add(accounts, r["account"] or "без аккаунта", revenue=sale, purchase=cost, profit=sale - cost, pieces=qty)
        _add(by_point, r["point"] or "без точки", revenue=sale, profit=sale - cost, pieces=qty)
    revenue, purchase = round(revenue, 2), round(purchase, 2)
    gross = round(revenue - purchase, 2)
    paid = payouts(conn, rows, codes)
    costs = list(extra)
    skipped = 0.0
    if with_expenses and start and end:
        for e in finance.list_expenses(conn, start, end):
            if e["article"] == PAYOUT_ARTICLE:
                skipped += e["amount"]
                continue
            costs.append({"article": e["article"], "amount": e["amount"], "day": e["day"], "from_expenses": True})
    costs_total = round(sum(c["amount"] for c in costs), 2)
    for table in (accounts, by_point):
        for got in table.values():
            got["margin"] = _pct(got["profit"], got["revenue"])
            got["pieces"] = int(got["pieces"])
    return {
        "start": start, "end": end, "rows": len(rows), "flagged": flagged, "orders": len(all_orders), "sold_orders": len(sold_orders),
        "revenue": revenue, "purchase": purchase, "gross": gross, "margin": _pct(gross, revenue), "pieces": pieces,
        "avg_check": round(revenue / len(sold_orders), 2) if sold_orders else None, "in_work": round(in_work, 2),
        "cancel_share": _pct(len(cancelled), len(all_orders)), "refuse_share": _pct(len(refused), len(all_orders)),
        "cancelled": len(cancelled), "refused": len(refused),
        "accounts": sorted(accounts.values(), key=lambda a: (-a["revenue"], a["name"])),
        "by_point": sorted(by_point.values(), key=lambda a: (-a["revenue"], a["name"])),
        "payouts": paid, "terms": terms_yield(conn, rows, codes), "costs": costs, "costs_total": costs_total,
        "skipped_payout_expenses": round(skipped, 2), "with_expenses": bool(with_expenses),
        "result": round(gross - paid["total"] - costs_total, 2),
    }


# ---- saved counts -----------------------------------------------------------------------------------------------------------------------

SAVED = ("id", "title", "start_day", "end_day", "author", "created_at")


def save(conn, title, rows: List[dict], result: dict, extra: List[dict], with_expenses: bool, now: str, author: str) -> int:
    """A snapshot of the count: the rows it took (without the phone: the file never had it read), the costs typed, the result as it was."""
    title = " ".join(str(title or "").split())
    if not title:
        raise FileError("Название расчёта: напишите, например «Ноябрь, все аккаунты».")
    if len(title) > MAX_TITLE:
        raise FileError("Название расчёта: не длиннее %d знаков." % MAX_TITLE)
    if not rows:
        raise FileError("Не выбрано ни одной строки.")
    cur = conn.execute("INSERT INTO finance_file_calc (title, start_day, end_day, rows_json, extra_json, result_json, author, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       (title, result["start"], result["end"], rows_json([{k: r[k] for k in ("i", "line", "day") + TEXTS
                                                                            + ("qty", "sum_mim", "sum_sale")} for r in rows]),
                        json.dumps({"extra": extra, "with_expenses": bool(with_expenses)}, ensure_ascii=False),
                        json.dumps(result, ensure_ascii=False), author, now))
    return int(cur.lastrowid)


def list_saved(conn) -> List[dict]:
    return [dict(zip(SAVED, r)) for r in conn.execute(
        "SELECT %s FROM finance_file_calc WHERE deleted_at = '' ORDER BY id DESC" % ", ".join(SAVED))]


def get_saved(conn, calc_id) -> dict:
    row = conn.execute("SELECT %s, rows_json, extra_json, result_json FROM finance_file_calc WHERE id = ? AND deleted_at = ''"
                       % ", ".join(SAVED), (int(calc_id),)).fetchone()
    if row is None:
        raise FileError("Такого расчёта нет (или он удалён).")
    out = dict(zip(SAVED, row[:len(SAVED)]))
    out["rows"], out["extra"], out["result"] = json.loads(row[-3]), json.loads(row[-2]), json.loads(row[-1])
    return out


def delete_saved(conn, calc_id, now: str, author: str) -> None:
    get_saved(conn, calc_id)
    conn.execute("UPDATE finance_file_calc SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, int(calc_id)))
