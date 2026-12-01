"""«Свои поля» (the owner 2026-12-02, step 6 of the system map: «настройки всех разделов внутри системы без доступа к коду»): the fields an
admin adds to the card of an order or of a client without the code — a name, a kind (text, number, date, yes/no, a list of values), «обязательное»
(soft: the empty field is lit in the card, nothing is blocked), for an order the funnel and the stages where it shows (none: everywhere), the
order, «скрыть» (shown nowhere, its values kept; a field is never deleted).

The values are a table of their own (custom_value: entity, id, field, value); no column of the orders or the clients and no rule reads them,
so nothing of the money, the stages or the table changes. Where they show: the card (a block «Дополнительные поля», the office only — a point
never sees them), the filters of «Заказы» and of CRM (the lists and the yes/no fields), the Excel file of «Заказы», the journal of the card
(who changed what) and «Календарь» (the date fields)."""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from typing import Dict, Iterable, List, Optional

from . import store

ENTITIES = {"order": "Заказ", "client": "Клиент (CRM)"}
KINDS = {"text": "Текст", "number": "Число", "date": "Дата", "bool": "Да/нет", "list": "Список значений"}
FILTERABLE = ("list", "bool")
NAME_MAX, TEXT_MAX, OPTION_MAX, OPTIONS_MAX = 60, 500, 80, 50
FIELDS = ("id", "entity", "name", "kind", "options", "required", "pipeline_id", "stages", "position", "hidden")
FILTER_KEY = re.compile(r"^cf(\d{1,9})$")          # a filter of a list: ?cf<id>=<value>


class FieldError(ValueError):
    """A refused field or value; the text is for the person."""


def _json_list(text) -> list:
    try:
        value = json.loads(text or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _row(row) -> dict:
    f = dict(zip(FIELDS, row))
    f["options"] = [str(o) for o in _json_list(f["options"])]
    f["stages"] = [int(s) for s in _json_list(f["stages"]) if str(s).lstrip("-").isdigit()]
    f["required"], f["hidden"] = bool(f["required"]), bool(f["hidden"])
    f["kind_label"] = KINDS.get(f["kind"], f["kind"])
    return f


def list_fields(conn, entity: Optional[str] = None, with_hidden: bool = True) -> List[dict]:
    """The fields (of one entity, or all: the orders' first), by their order."""
    where, args = ["1"], []
    if entity:
        where.append("entity = ?")
        args.append(entity)
    if not with_hidden:
        where.append("hidden = 0")
    return [_row(r) for r in conn.execute("SELECT %s FROM custom_field WHERE %s ORDER BY entity != 'order', position, id"
                                          % (", ".join(FIELDS), " AND ".join(where)), args)]


def get_field(conn, field_id) -> dict:
    row = conn.execute("SELECT %s FROM custom_field WHERE id = ?" % ", ".join(FIELDS), (field_id,)).fetchone()
    if row is None:
        raise FieldError("Такого поля нет.")
    return _row(row)


def _one_line(text, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _options(text) -> List[str]:
    out = []
    for line in str(text or "").splitlines():
        value = _one_line(line, OPTION_MAX)
        if value and value.lower() not in {o.lower() for o in out}:
            out.append(value)
    if len(out) > OPTIONS_MAX:
        raise FieldError("В списке не больше %d значений." % OPTIONS_MAX)
    return out


def save_field(conn, field_id, *, entity: str, name: str, kind: str, options: str = "", required: bool = False, pipeline_id=None,
               stages: Iterable = (), hidden: bool = False, now: str, author: str) -> int:
    """Add (`field_id` None) or change a field. The entity and the kind of a field are kept as made (its values were checked by that kind).
    A list needs its values; a value taken out of the list stays in the cards that have it (shown as it is). The journal «Настройки» gets it
    (write_audit commits). The id back."""
    name = _one_line(name, NAME_MAX)
    if not name:
        raise FieldError("Напишите название поля.")
    old = get_field(conn, field_id) if field_id else None
    if old:
        entity, kind = old["entity"], old["kind"]
    if entity not in ENTITIES:
        raise FieldError("Выберите, для чего поле: заказ или клиент.")
    if kind not in KINDS:
        raise FieldError("Выберите тип поля.")
    values = _options(options) if kind == "list" else []
    if kind == "list" and not values:
        raise FieldError("Впишите значения списка, по одному в строке.")
    same = [r[0] for r in conn.execute("SELECT id, name FROM custom_field WHERE entity = ?", (entity,)) if r[1].lower() == name.lower()]   # sqlite's lower() is ASCII only
    if same and (not old or same[0] != old["id"]):
        raise FieldError("Поле с таким названием уже есть.")
    funnel, kept = None, []
    if entity == "order":
        try:
            funnel = int(pipeline_id) if str(pipeline_id or "").strip() else None
        except ValueError:
            funnel = None
        if funnel is not None and not conn.execute("SELECT 1 FROM order_pipeline WHERE id = ?", (funnel,)).fetchone():
            raise FieldError("Такой воронки нет.")
        ids = sorted({int(s) for s in stages if str(s).strip().isdigit()})
        known = {r[0]: r[1] for r in conn.execute("SELECT id, pipeline_id FROM order_stage")}
        kept = [s for s in ids if s in known and (funnel is None or known[s] == funnel)]
    row = (name, json.dumps(values, ensure_ascii=False), int(bool(required)), funnel, json.dumps(kept), int(bool(hidden)))
    if old:
        conn.execute("UPDATE custom_field SET name = ?, options = ?, required = ?, pipeline_id = ?, stages = ?, hidden = ? WHERE id = ?",
                     row + (old["id"],))
        field_id = old["id"]
    else:
        last = conn.execute("SELECT COALESCE(MAX(position), 0) FROM custom_field WHERE entity = ?", (entity,)).fetchone()[0]
        field_id = conn.execute("INSERT INTO custom_field (name, options, required, pipeline_id, stages, hidden, entity, kind, position, created_at, "
                                "created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)", row + (entity, kind, last + 1, now, author)).lastrowid
    store.write_audit(conn, now, author, "custom_field", {"field": field_id, "entity": entity, "name": name, "kind": kind, "options": values,
                                                          "required": bool(required), "funnel": funnel, "stages": kept, "hidden": bool(hidden),
                                                          "new": old is None})
    return field_id


def shift_field(conn, field_id, step: int, now: str, author: str) -> None:
    """«↑» / «↓»: the field changes places with its neighbour among the fields of its entity."""
    f = get_field(conn, field_id)
    ids = [x["id"] for x in list_fields(conn, f["entity"])]
    at = ids.index(f["id"])
    to = at + (1 if step > 0 else -1)
    if not 0 <= to < len(ids):
        return
    ids[at], ids[to] = ids[to], ids[at]
    for position, fid in enumerate(ids, start=1):
        conn.execute("UPDATE custom_field SET position = ? WHERE id = ?", (position, fid))
    store.write_audit(conn, now, author, "custom_field_order", {"entity": f["entity"], "ids": ids})


# ---- the values ------------------------------------------------------------------------------------------------------------------------

def _day(text: str) -> str:
    text = str(text or "").strip()
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return ""


def clean(field: dict, raw) -> str:
    """The value to keep of what was typed ("" — empty: no row); FieldError with the reason when it is not of the field's kind."""
    kind = field["kind"]
    if kind == "bool":
        return "1" if str(raw or "").strip().lower() in ("1", "on", "true", "да") else ""
    text = _one_line(raw, TEXT_MAX)
    if not text:
        return ""
    if kind == "number":
        try:
            number = float(text.replace(" ", "").replace(" ", "").replace(",", "."))
        except ValueError:
            raise FieldError("«%s»: нужно число." % field["name"])
        if math.isnan(number) or math.isinf(number):
            raise FieldError("«%s»: нужно число." % field["name"])
        return str(int(number)) if number == int(number) and abs(number) < 1e15 else ("%.6f" % number).rstrip("0").rstrip(".")
    if kind == "date":
        day = _day(text)
        if not day:
            raise FieldError("«%s»: нужна дата." % field["name"])
        return day
    if kind == "list":
        if text not in field["options"]:
            raise FieldError("«%s»: выберите значение из списка." % field["name"])
        return text
    return text


def shown(field: dict, value: str) -> str:
    """The value as a person reads it: a date ДД.ММ.ГГГГ, yes/no «Да», a number with a comma."""
    if not value:
        return ""
    if field["kind"] == "date":
        return "%s.%s.%s" % (value[8:10], value[5:7], value[:4]) if len(value) >= 10 else value
    if field["kind"] == "bool":
        return "Да" if value == "1" else ""
    if field["kind"] == "number":
        return value.replace(".", ",")
    return value


def values_of(conn, entity: str, entity_id) -> Dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT field_id, value FROM custom_value WHERE entity = ? AND entity_id = ?", (entity, entity_id))}


def visible_on(field: dict, pipeline_id=None, stage_id=None) -> bool:
    """A field of an order shows on the card of an order of that funnel and stage (a client's field everywhere)."""
    if field["entity"] != "order":
        return True
    if field["pipeline_id"] is not None and pipeline_id is not None and int(field["pipeline_id"]) != int(pipeline_id):
        return False
    return not field["stages"] or stage_id is None or int(stage_id) in field["stages"]


def card(conn, entity: str, entity_id, pipeline_id=None, stage_id=None) -> List[dict]:
    """The block «Дополнительные поля» of a card: the fields not hidden that show on it, each {"field", "value", "shown", "missing"} —
    `missing`: «обязательное» and empty (lit, never blocking)."""
    have = values_of(conn, entity, entity_id)
    out = []
    for f in list_fields(conn, entity, with_hidden=False):
        if not visible_on(f, pipeline_id, stage_id):
            continue
        value = have.get(f["id"], "")
        out.append({"field": f, "value": value, "shown": shown(f, value), "missing": f["required"] and not value})
    return out


def save_values(conn, entity: str, entity_id, typed: Dict[int, str], now: str, author: str) -> List[str]:
    """The values of a card's form: `typed` {field id: what was typed} — only the fields the form showed (a yes/no unticked comes as "").
    Every value is checked first (one wrong: nothing saved, FieldError); a change goes to the journal of the card — of an order its feed
    (grey), of a client its «События». Committed. The lines of the journal back (nothing changed: [])."""
    fields = {f["id"]: f for f in list_fields(conn, entity, with_hidden=False)}
    have = values_of(conn, entity, entity_id)
    changes = []
    for field_id, raw in typed.items():
        f = fields.get(int(field_id))
        if f is None:
            continue
        if f["kind"] == "list" and _one_line(raw, TEXT_MAX) == have.get(f["id"], ""):
            continue                                       # kept as it is, even when taken out of the list since
        value = clean(f, raw)
        if value != have.get(f["id"], ""):
            changes.append((f, have.get(f["id"], ""), value))
    lines = []
    for f, old, new in changes:
        if new:
            conn.execute("INSERT INTO custom_value (entity, entity_id, field_id, value, updated_at, updated_by) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT (entity, entity_id, field_id) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                         "updated_by = excluded.updated_by", (entity, entity_id, f["id"], new, now, author))
        else:
            conn.execute("DELETE FROM custom_value WHERE entity = ? AND entity_id = ? AND field_id = ?", (entity, entity_id, f["id"]))
        line = change_text(f, old, new)
        lines.append(line)
        if entity == "order":
            from . import orders
            orders.add_event(conn, entity_id, now, author, "field", line, level="grey")
        else:
            conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                         (now, author, "client_field", json.dumps({"client": int(entity_id), "field": f["id"], "text": line}, ensure_ascii=False)))
    conn.commit()
    return lines


def change_text(field: dict, old: str, new: str) -> str:
    a, b = shown(field, old) or ("Нет" if field["kind"] == "bool" else ""), shown(field, new) or ("Нет" if field["kind"] == "bool" else "")
    if field["kind"] == "bool":
        return "Поле «%s»: %s → %s" % (field["name"], a, b)
    if not old:
        return "Поле «%s» заполнено: «%s»" % (field["name"], b)
    if not new:
        return "Поле «%s» очищено (было «%s»)" % (field["name"], a)
    return "Поле «%s»: «%s» → «%s»" % (field["name"], a, b)


# ---- the filters of the lists, the file, the calendar ----------------------------------------------------------------------------------

def filter_fields(conn, entity: str) -> List[dict]:
    """The fields a list filters by: the lists and the yes/no fields, not hidden."""
    return [f for f in list_fields(conn, entity, with_hidden=False) if f["kind"] in FILTERABLE]


def read_filters(conn, entity: str, args) -> Dict[str, str]:
    """{«cf<id>»: value} of the GET parameters that are a filter of a field there is: a list's value, or «1» / «0» of a yes/no."""
    fields = {f["id"]: f for f in filter_fields(conn, entity)}
    out = {}
    for key in list(args.keys()):
        m = FILTER_KEY.match(str(key))
        if not m or int(m.group(1)) not in fields:
            continue
        f, value = fields[int(m.group(1))], str(args.get(key) or "").strip()
        if (f["kind"] == "bool" and value in ("1", "0")) or (f["kind"] == "list" and value in f["options"]):
            out[key] = value
    return out


def matching(conn, entity: str, filters: Dict[str, str]) -> Optional[set]:
    """The ids (of orders or clients) every filter holds for; None when no filter is set. «Нет» of a yes/no: anything not ticked."""
    found = None
    for key, value in filters.items():
        field_id = int(FILTER_KEY.match(key).group(1))
        ticked = {r[0] for r in conn.execute("SELECT entity_id FROM custom_value WHERE entity = ? AND field_id = ? AND value = ?",
                                             (entity, field_id, "1" if value == "0" else value))}
        if value == "0":
            table = "order_card" if entity == "order" else "client"
            ids = {r[0] for r in conn.execute("SELECT id FROM %s" % table)} - ticked
        else:
            ids = ticked
        found = ids if found is None else found & ids
    return found


def export_columns(conn, entity: str = "order") -> List[dict]:
    """The fields of the Excel file: not hidden, in their order."""
    return list_fields(conn, entity, with_hidden=False)


def export_values(conn, entity: str, ids: Iterable[int]) -> Dict[int, Dict[int, str]]:
    """{id: {field id: value as read}} of the rows of the file, in one read."""
    wanted = set(int(i) for i in ids)
    fields = {f["id"]: f for f in list_fields(conn, entity)}
    out: Dict[int, Dict[int, str]] = {}
    for entity_id, field_id, value in conn.execute("SELECT entity_id, field_id, value FROM custom_value WHERE entity = ?", (entity,)):
        if entity_id in wanted and field_id in fields:
            out.setdefault(entity_id, {})[field_id] = shown(fields[field_id], value)
    return out


def date_values(conn, start: str, end: str) -> List[dict]:
    """The dates of the date fields (not hidden) in start..end (ISO, both in): [{"entity", "entity_id", "field", "day"}], by day."""
    fields = {f["id"]: f for f in list_fields(conn, with_hidden=False) if f["kind"] == "date"}
    if not fields:
        return []
    rows = conn.execute("SELECT entity, entity_id, field_id, value FROM custom_value WHERE field_id IN (%s) AND value >= ? AND value <= ? "
                        "ORDER BY value, entity, entity_id" % ",".join("?" * len(fields)), list(fields) + [start, end])
    return [{"entity": e, "entity_id": i, "field": fields[f], "day": v} for e, i, f, v in rows if _valid_day(v)]


def _valid_day(text: str) -> bool:
    try:
        date.fromisoformat(str(text)[:10])
        return True
    except ValueError:
        return False
