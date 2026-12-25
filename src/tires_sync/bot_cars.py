"""«Машины и размеры» (the owner 2026-12-25): the cars and their factory sizes for «Подбор по машине» of the bot (bot_catalog, the switch
«cars») and for the site (GET /api/site/v1/cars, the site's key). Empty by default: the owner adds them by hand or imports the JSON of the
site. One record, the format offered to the site (may still change): {"brand": "Kia", "model": "Rio", "years": "2017–2023",
"sizes": ["185/65 R15", "195/55 R16"], "slug": "kia-rio"}. A record removed is kept marked «off» and can be returned; every change is in
the journal of actions (what was → what became). Kept in app_state (one JSON)."""
from __future__ import annotations

import json
import re
from typing import List, Tuple

from . import bot_parse, store

KEY = "bot_cars"
ROWS_MAX = 3000
NAME_MAX = 60
YEARS_MAX = 20
SIZES_MAX = 12
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "c",
                "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def _load(conn) -> list:
    try:
        found = json.loads(store.get_state(conn, KEY) or "[]")
    except ValueError:
        found = []
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def all_rows(conn) -> List[dict]:
    """Every record, the removed ones too (off: True), in the order kept."""
    return [{"brand": str(r.get("brand") or ""), "model": str(r.get("model") or ""), "years": str(r.get("years") or ""),
             "sizes": [str(s) for s in (r.get("sizes") or []) if isinstance(s, str)], "slug": str(r.get("slug") or ""),
             "off": bool(r.get("off"))} for r in _load(conn)]


def active(conn) -> List[dict]:
    return [r for r in all_rows(conn) if not r["off"]]


def api_list(conn) -> List[dict]:
    """What the site gets: the records in use, without the marks of the panel."""
    return [{k: r[k] for k in ("brand", "model", "years", "sizes", "slug")} for r in active(conn)]


def slug_of(brand: str, model: str) -> str:
    raw = "".join(_TR.get(ch, ch) for ch in ("%s %s" % (brand, model)).lower())
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:80]


def size_text(raw: str) -> str:
    """«205/55 R16» of a size written any way; ValueError when it is not a full size."""
    got = bot_parse.size(str(raw or ""))
    if not (got.get("width") and got.get("profile") and got.get("diameter")):
        raise ValueError("Размер «%s»: нужен полный размер, например 205/55 R16." % str(raw)[:30])
    return "%d/%d R%d" % (got["width"], got["profile"], got["diameter"])


def clean(raw: dict, where: str) -> dict:
    """One record checked and written the same way; ValueError with the place of the mistake."""
    if not isinstance(raw, dict):
        raise ValueError("%s: запись должна быть объектом {…}." % where)
    brand = " ".join(str(raw.get("brand") or "").split())[:NAME_MAX]
    model = " ".join(str(raw.get("model") or "").split())[:NAME_MAX]
    if not brand or not model:
        raise ValueError("%s: нужны марка и модель." % where)
    years = " ".join(str(raw.get("years") or "").split())[:YEARS_MAX]
    sizes_raw = raw.get("sizes") or []
    if isinstance(sizes_raw, str):
        sizes_raw = [s for s in re.split(r"[,;\n]", sizes_raw) if s.strip()]
    if not isinstance(sizes_raw, list):
        raise ValueError("%s: размеры — списком." % where)
    sizes = []
    for s in sizes_raw[:SIZES_MAX]:
        try:
            text = size_text(s)
        except ValueError as err:
            raise ValueError("%s %s: %s" % (where, brand + " " + model, err)) from None
        if text not in sizes:
            sizes.append(text)
    slug = str(raw.get("slug") or "").strip().lower() or slug_of(brand, model)
    if not SLUG.match(slug):
        raise ValueError("%s %s: адрес (slug) — латиница, цифры и дефис, например kia-rio." % (where, brand + " " + model))
    return {"brand": brand, "model": model, "years": years, "sizes": sizes, "slug": slug, "off": bool(raw.get("off"))}


def _name(r: dict) -> str:
    return "%s %s" % (r["brand"], r["model"])


def _line(r: dict) -> str:
    return "%s %s%s: %s" % (r["brand"], r["model"], (" " + r["years"]) if r["years"] else "", ", ".join(r["sizes"]) or "—")


def _write(conn, new: List[dict], now: str, author: str, how: str) -> List[str]:
    """Keep the list; the journal: added, changed (было → стало), removed, returned. Returns the lines of what changed."""
    if len(new) > ROWS_MAX:
        raise ValueError("Не больше %d машин." % ROWS_MAX)
    seen = set()
    for r in new:
        if r["slug"] in seen:
            raise ValueError("Адрес (slug) «%s» повторяется: у каждой машины свой." % r["slug"])
        seen.add(r["slug"])
    old = {r["slug"]: r for r in all_rows(conn)}
    added, changed, removed, returned = [], [], [], []
    for r in new:
        was = old.get(r["slug"])
        if was is None:
            if not r["off"]:
                added.append(_line(r))
            continue
        if was["off"] and not r["off"]:
            returned.append(_name(r))
        elif not was["off"] and r["off"]:
            removed.append(_name(r))
        elif _line(was) != _line(r):
            changed.append({"было": _line(was), "стало": _line(r)})
    gone = [r for s, r in old.items() if s not in seen]           # a row emptied or its address changed: kept as removed (can be returned)
    removed += [_name(r) for r in gone if not r["off"]]
    new = list(new) + [dict(r, off=True) for r in gone]
    if not (added or changed or removed or returned):
        return []
    store.set_state(conn, KEY, json.dumps(new, ensure_ascii=False))
    detail = {"how": how}
    for k, v in (("added", added), ("changed", changed), ("removed", removed), ("returned", returned)):
        if v:
            detail[k] = v[:50]
            if len(v) > 50:
                detail[k + "_more"] = len(v) - 50
    store.write_audit(conn, now, author, "bot_cars", detail)
    conn.commit()
    lines = ["добавлено %d" % len(added)] if added else []
    lines += ["изменено %d" % len(changed)] if changed else []
    lines += ["удалено %d" % len(removed)] if removed else []
    lines += ["возвращено %d" % len(returned)] if returned else []
    return lines


def save_form(conn, form, now: str, author: str) -> List[str]:
    """One «Сохранить» of the table: rows car_<i>_brand/model/years/sizes/slug, car_<i>_del (remove), car_<i>_back (return);
    empty new rows are skipped."""
    count = int(form.get("count") or 0) if str(form.get("count") or "").isdigit() else 0
    old = all_rows(conn)
    new = []
    for i in range(min(count, ROWS_MAX + 20)):
        field = lambda name: form.get("car_%d_%s" % (i, name)) or ""             # noqa: E731
        if not any(str(field(n)).strip() for n in ("brand", "model", "years", "sizes", "slug")):
            continue
        r = clean({"brand": field("brand"), "model": field("model"), "years": field("years"), "sizes": field("sizes"),
                   "slug": field("slug")}, "Строка %d" % (i + 1))
        was_off = i < len(old) and old[i]["off"]
        r["off"] = (was_off and field("back") != "1") or field("del") == "1"
        new.append(r)
    return _write(conn, new, now, author, "form")


def import_json(conn, raw: str, now: str, author: str, replace: bool = False) -> Tuple[List[str], int]:
    """«Импорт JSON»: a list of records (or {"cars": [...]}); a record with a known slug replaces it, a new one is added; `replace` — the
    records not in the file are removed (kept as removed). (the lines changed, the records read)."""
    try:
        data = json.loads(str(raw or ""))
    except (ValueError, RecursionError):
        raise ValueError("Не JSON: проверьте скобки и кавычки.") from None
    if isinstance(data, dict):
        data = data.get("cars")
    if not isinstance(data, list) or not data:
        raise ValueError("Нужен список машин: [{\"brand\": \"Kia\", \"model\": \"Rio\", \"sizes\": [\"185/65 R15\"]}, …].")
    got = [clean(r, "Запись %d" % (i + 1)) for i, r in enumerate(data)]
    for r in got:
        r["off"] = False
    by_slug = {r["slug"]: r for r in got}
    new = []
    for r in all_rows(conn):
        if r["slug"] in by_slug:
            new.append(by_slug.pop(r["slug"]))
        else:
            new.append(dict(r, off=True) if replace else r)
    new += [r for r in got if r["slug"] in by_slug]
    return _write(conn, new, now, author, "import"), len(got)


def history(conn, limit: int = 20) -> List[dict]:
    out = []
    for at, who, detail in conn.execute("SELECT at, author, detail FROM audit WHERE action = 'bot_cars' ORDER BY id DESC LIMIT ?", (limit,)):
        try:
            d = json.loads(detail or "{}")
        except ValueError:
            d = {}
        lines = ["Добавлено: " + "; ".join(d["added"])] if d.get("added") else []
        lines += ["Изменено: %s → %s" % (c.get("было"), c.get("стало")) for c in d.get("changed") or [] if isinstance(c, dict)]
        lines += ["Удалено: " + ", ".join(d["removed"])] if d.get("removed") else []
        lines += ["Возвращено: " + ", ".join(d["returned"])] if d.get("returned") else []
        out.append({"at": at, "author": who, "how": "импорт" if d.get("how") == "import" else "таблица", "lines": lines})
    return out
