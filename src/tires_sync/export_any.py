"""«Выгрузить» anywhere (the owner 2026-12-10): the rows a page lists under its search and filters, as a file of the fields the person
ticks, in the order they set — .xlsx, or .csv (UTF-8 with a BOM, «;» between the fields: Excel of a Russian Windows opens it as is).

A section describes its fields once (Spec: a key, a label, who may see it). Who sees a field:
- ALL — everybody who sees the page;
- OFFICE — the staff, never a point nor a client (the sum of an order, WebMIM, the channel…);
- MONEY — the right «видеть закупку и прибыль» (users.RIGHTS["money"]) and never a point nor a client: the purchase, the profit, the
  bonus, ЕЖ. A field the person may not see is never offered, never written into the file, whatever the address asks.
The choice (the fields in their order and the format) is remembered per person and section (user_prefs «export.<section>»): «Как в
прошлый раз». No choice in the address (an old link, a link of the selected rows) = the section's default fields: the file of before.

Nothing in a cell can be run by Excel: .xlsx — a text is always a text cell; .csv — a text starting as a formula gets «'» in front.
Read only: nothing but the person's own choice is written anywhere."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence

ALL, OFFICE, MONEY = "all", "office", "money"
FORMATS = ("xlsx", "csv")
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_TYPE = "text/csv"
PREF = "export.%s"
SECTION = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
FORBIDDEN = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff￾￿]")        # signs a sheet cannot hold (XML 1.0 forbids these too)
NUMBERISH = re.compile(r"^[+-][\d\s().,%+-]*$")                                    # «+7 (921) 000-00-00», «-5»: no letters, nothing to run
SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    who: str = ALL
    width: int = 16


@dataclass(frozen=True)
class Spec:
    section: str                                  # the key of the remembered choice: a few latin letters
    title: str                                    # the name of the sheet and of the window
    fields: Sequence[Field]
    default: Sequence[str] = field(default_factory=tuple)      # the keys of the file of before (empty: every field)
    filename: str = ""                            # «orders» → orders-2026-12-10.xlsx

    def __post_init__(self):
        if not SECTION.match(self.section):
            raise ValueError("bad section")


def may_see(f: Field, money: bool, office: bool) -> bool:
    return f.who == ALL or (f.who == OFFICE and office) or (f.who == MONEY and money and office)


def offered(spec: Spec, money: bool, office: bool) -> List[Field]:
    """The fields the person may choose, in the section's order."""
    return [f for f in spec.fields if may_see(f, money, office)]


def default_keys(spec: Spec, money: bool, office: bool) -> List[str]:
    keys = {f.key for f in offered(spec, money, office)}
    return [k for k in (spec.default or [f.key for f in spec.fields]) if k in keys]


def _pos(value, fallback: int) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return float(fallback)


def pick(spec: Spec, args, money: bool, office: bool) -> List[Field]:
    """The fields of the file: the ticked ones (`xc`, repeated) in the order of their numbers (`xo_<key>`, the window without a script) or as
    sent; a field not offered is dropped. Nothing asked (an old link) or nothing left: the default fields."""
    by_key = {f.key: f for f in offered(spec, money, office)}
    asked = [k for k in (args.getlist("xc") if hasattr(args, "getlist") else list(args.get("xc") or [])) if k in by_key]
    asked = list(dict.fromkeys(asked))                                   # one column a field
    if not asked:
        return [by_key[k] for k in default_keys(spec, money, office)]
    order = {k: (_pos(args.get("xo_" + k), i + 1), i) for i, k in enumerate(asked)}
    return [by_key[k] for k in sorted(asked, key=lambda k: order[k])]


def fmt_of(args) -> str:
    return "csv" if str(args.get("xf") or "") == "csv" else "xlsx"


def _text(value) -> str:
    return FORBIDDEN.sub("", str(value))


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def safe_text(text: str) -> str:
    """A text of a person never becomes a formula in a spreadsheet: «'» in front of one that starts as a formula does; a phone or a number
    with its sign («+7 900…», «-5») stays as it is."""
    if text[:1] in ("=", "@", "\t", "\r") or (text[:1] in ("+", "-") and not NUMBERISH.match(text)):
        return "'" + text
    return text


def _csv_cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, float):
        return ("%.2f" % value).rstrip("0").rstrip(".").replace(".", ",") if value != int(value) else str(int(value))
    if isinstance(value, int):
        return str(value)
    return safe_text(_text(value))                                       # never a formula when Excel opens the file


def _total_row(fields: Sequence[Field], total: Optional[dict]) -> Optional[list]:
    """«Итого» (a file of before had it): the totals of the fields that have one; «Итого» in the first column without a total of its own."""
    if not total:
        return None
    values = [total.get(f.key) for f in fields]
    free = next((i for i, v in enumerate(values) if v is None), None)
    if free is not None:
        values[free] = "Итого"
    return values


def _xlsx(title: str, fields: Sequence[Field], rows: Iterable[dict], caption: str = "", total: Optional[dict] = None) -> bytes:
    import openpyxl
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = (SHEET_BAD.sub(" ", title) or "Лист")[:31]
    if caption:                                                          # a line above the header (the journal's period), as before
        sheet.append([_text(caption)])
    sheet.append([None] * len(fields))
    head = sheet.max_row
    for column, f in enumerate(fields, start=1):
        cell = sheet.cell(row=head, column=column)
        cell.value = _text(f.label)
        cell.data_type = "s"                                             # an own field named «=…»: a text too
        cell.font = Font(bold=True)
    last = _total_row(fields, total)
    for values in [[row.get(f.key) for f in fields] for row in rows] + ([last] if last else []):
        sheet.append([None] * len(values))
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(row=sheet.max_row, column=column)
            if _number(value):
                cell.value = value
            else:
                cell.value = _text("" if value is None else ("да" if value is True else "нет" if value is False else value))
                cell.data_type = "s"                                     # a text, never a formula, whatever it starts with
    if last:
        for cell in sheet[sheet.max_row]:
            cell.font = Font(bold=True)
    for index, f in enumerate(fields, start=1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = f.width
    sheet.freeze_panes = "A%d" % (head + 1)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _csv(fields: Sequence[Field], rows: Iterable[dict], total: Optional[dict] = None) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([_csv_cell(f.label) for f in fields])
    for row in rows:
        writer.writerow([_csv_cell(row.get(f.key)) for f in fields])
    last = _total_row(fields, total)
    if last:
        writer.writerow([_csv_cell(v) for v in last])
    return ("﻿" + out.getvalue()).encode("utf-8")                   # the BOM: Excel reads the Cyrillic right


def write(spec: Spec, fields: Sequence[Field], rows: Iterable[dict], fmt: str, caption: str = "", total: Optional[dict] = None) -> bytes:
    """The file: a header of the labels, a row a dict (a missing key — an empty cell); `caption` — a line above the header (.xlsx only);
    `total` — the last line «Итого» ({key: total}). ImportError (no openpyxl) for .xlsx only."""
    return _csv(fields, rows, total) if fmt == "csv" else _xlsx(spec.title, fields, rows, caption, total)


def mimetype(fmt: str) -> str:
    return CSV_TYPE if fmt == "csv" else XLSX_TYPE


# ---- the remembered choice («Как в прошлый раз») -----------------------------------------------------------------------------------

def remembered(conn, login: str, spec: Spec) -> Optional[dict]:
    """{"c": [keys], "f": "xlsx"|"csv"} of the person's last file of the section, or None."""
    from . import user_prefs
    try:
        value = user_prefs.get(conn, login, PREF % spec.section)
    except user_prefs.PrefError:
        return None
    if not isinstance(value, dict) or not isinstance(value.get("c"), list):
        return None
    return {"c": [str(k) for k in value["c"] if isinstance(k, str)][:200], "f": "csv" if value.get("f") == "csv" else "xlsx"}


def remember(conn, login: str, spec: Spec, fields: Sequence[Field], fmt: str, now: str) -> None:
    from . import user_prefs
    if not login:
        return
    try:
        user_prefs.put(conn, login, PREF % spec.section, {"c": [f.key for f in fields], "f": fmt}, now)
    except user_prefs.PrefError:                                         # too many fields to keep: the file goes all the same
        pass


def dialog(spec: Spec, money: bool, office: bool, action: str, carry: Sequence[tuple], last: Optional[dict]) -> dict:
    """What the window «Выгрузить» draws: the offered fields (the last choice first in its order, then the rest), which are ticked (the
    last choice, else the defaults), the format, the filters of the page to send along (`carry`: (name, value) pairs)."""
    fields = offered(spec, money, office)
    keys = [f.key for f in fields]
    defaults = default_keys(spec, money, office)
    last_keys = [k for k in (last or {}).get("c", []) if k in keys]
    ticked = last_keys or defaults
    first = last_keys or [k for k in keys if k in defaults]
    order = list(dict.fromkeys(first + keys))
    by_key = {f.key: f for f in fields}
    own = {"xc", "xf", "x", "xk"}
    return {"section": spec.section, "title": spec.title, "action": action,
            "fields": [{"key": k, "label": by_key[k].label, "on": k in ticked, "pos": i + 1, "money": by_key[k].who == MONEY}
                       for i, k in enumerate(order)],
            "defaults": defaults, "last": last_keys, "fmt": (last or {}).get("f") or "xlsx",
            "carry": [(k, v) for k, v in carry if k not in own and not str(k).startswith("xo_")]}
