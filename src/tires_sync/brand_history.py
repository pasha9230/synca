"""«Бренды и наценки» with dates (the owner 2026-12-04): the journal of every change of a brand's % and the changes planned ahead.

The feed's percents live in the active settings («BRAND|season» → pct_small / pct_large, settings_store). Here, one row per field:
  start     — the value the brand had when this journal began («с самого начала», valid_from ''): nothing of the feed changes by it;
  done      — a change made: «Применить» of the working draft (valid_from = the Moscow day of it), a rollback, or a planned one applied;
  planned   — «Действует с» in the future: the settings do not change now; `apply_due` (run by the hourly cycle and orders-tick) makes a
              settings version with it on its day, then the row is «done» with valid_from = that day;
  cancelled — a planned one cancelled by a person (or replaced by a newer plan of the same field and day).

`DatedPricing` (calc_terms.pricing_of): the active pricing, a dict as before, that also tells the pricing in force on a past day — the
sign of a brand's % on the day of an order or a sale (calc_terms.kind_of), so a change of the sign on the 1st never turns past orders.
A day from the last change on: the active pricing itself (what the feed uses). A field with no row: the active value."""
from __future__ import annotations

import copy
import json
import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

FIELDS = ("pct_small", "pct_large")
FIELD_NAMES = {"pct_small": "до R17", "pct_large": "от R18"}
SEASON_NAMES = {"winter": "зима", "summer": "лето", "all": "всесезонные", "": "все сезоны"}
SEEDED_KEY = "brand_pricing_log.seeded"
STATUS_NAMES = {"start": "с самого начала", "done": "изменено", "planned": "запланировано", "cancelled": "отменено"}
COLUMNS = ("id, pkey, field, old_value, new_value, valid_from, status, created, author, source, applied_at, cancelled_at, cancelled_by,"
           " error")


def msk_day(now_iso: str) -> str:
    """The Moscow day of a UTC moment of the panel («2026-12-01T21:30:00» → «2026-12-02»); a bare day stays as it is."""
    text = str(now_iso or "")
    if len(text) <= 10:
        return text[:10]
    try:
        return (datetime.fromisoformat(text[:19]) + timedelta(hours=3)).date().isoformat()
    except ValueError:
        return text[:10]


def _num(value) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _values(pricing: Optional[dict]) -> Dict[Tuple[str, str], Optional[float]]:
    out = {}
    for key, rule in (pricing or {}).items():
        if isinstance(rule, dict):
            for field in FIELDS:
                out[(key, field)] = _num(rule.get(field))
    return out


def seeded(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM app_state WHERE key = ? AND value = '1'", (SEEDED_KEY,)).fetchone())


def seed(conn, pricing: Optional[dict], now: str, author: str = "система") -> int:
    """The «start» rows of the current values, once (no commit: the caller's). The number of rows written."""
    if seeded(conn):
        return 0
    rows = [(key, field, value) for (key, field), value in sorted(_values(pricing).items()) if value is not None]
    conn.executemany("INSERT INTO brand_pricing_log (pkey, field, old_value, new_value, valid_from, status, created, author, source)"
                     " VALUES (?,?,NULL,?,'','start',?,?,'start')", [(k, f, v, now, author) for k, f, v in rows])
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, '1')", (SEEDED_KEY,))
    return len(rows)


def seed_from_active(conn, now: str) -> None:
    """At the base's start (store._migrate): the start rows of the active settings, when there are some and the journal has none yet."""
    if seeded(conn):
        return
    row = conn.execute("SELECT v.json FROM settings_active a JOIN settings_version v ON v.id = a.version_id").fetchone()
    if row is None:
        return
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not seeded(conn):                       # another process was first
            seed(conn, json.loads(row[0]).get("pricing") or {}, now)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


def record(conn, old_pricing: Optional[dict], new_pricing: Optional[dict], valid_from: str, now: str, author: str, source: str) -> int:
    """«done» rows of every field that differs between two pricings (inside the caller's transaction). The journal is seeded from
    `old_pricing` first, when it is not yet. The number of rows written."""
    seed(conn, old_pricing, now)
    old, new = _values(old_pricing), _values(new_pricing)
    rows = [(k, f, old.get((k, f)), new.get((k, f))) for (k, f) in sorted(set(old) | set(new)) if old.get((k, f)) != new.get((k, f))]
    conn.executemany("INSERT INTO brand_pricing_log (pkey, field, old_value, new_value, valid_from, status, created, author, source,"
                     " applied_at) VALUES (?,?,?,?,?,'done',?,?,?,?)",
                     [(k, f, o, n, valid_from, now, author, source, now) for k, f, o, n in rows])
    return len(rows)


def _row(r) -> dict:
    out = dict(zip([c.strip() for c in COLUMNS.split(",")], r))
    brand, _, season = out["pkey"].rpartition("|")
    out.update(brand=brand, brand_label=re.sub(r"^S\d+:", "", brand), season=season, season_name=SEASON_NAMES.get(season, season),
               field_name=FIELD_NAMES.get(out["field"], out["field"]), status_name=STATUS_NAMES.get(out["status"], out["status"]))
    return out


def planned(conn) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM brand_pricing_log WHERE status = 'planned' ORDER BY valid_from, id" % COLUMNS)]


def journal(conn, brand: str = "", limit: int = 200) -> List[dict]:
    """The changes, the newest first (by «когда изменено»); `brand`: only that brand («start» rows too then: where its history begins)."""
    if brand:
        rows = conn.execute("SELECT %s FROM brand_pricing_log WHERE pkey LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?" % COLUMNS,
                            (brand.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "|%", limit))
    else:
        rows = conn.execute("SELECT %s FROM brand_pricing_log WHERE status != 'start' ORDER BY id DESC LIMIT ?" % COLUMNS, (limit,))
    return [_row(r) for r in rows]


def brands_in_journal(conn) -> List[str]:
    return sorted({r[0].rpartition("|")[0] for r in conn.execute("SELECT DISTINCT pkey FROM brand_pricing_log")})


def value_on(conn, active_pricing: Optional[dict], key: str, field: str, day: str) -> Optional[float]:
    """The value of a field on `day` as planned now: the active value, then the planned rows up to that day in order."""
    value = _values(active_pricing).get((key, field))
    for r in conn.execute("SELECT new_value FROM brand_pricing_log WHERE status = 'planned' AND pkey = ? AND field = ? AND valid_from <= ?"
                          " ORDER BY valid_from, id", (key, field, day)):
        value = r[0]
    return value


def check_limit(entries, pct_limit: float) -> None:
    """A planned % is applied with no second confirmation: beyond the settings' limit it is refused (applied today it needs one)."""
    for brand, season, small, large in entries:
        for field, value in (("pct_small", small), ("pct_large", large)):
            if value is not None and abs(float(value)) > float(pct_limit):
                raise ValueError("%s, %s, %s: %g %% — больше допустимого ±%g %%; запланировать нельзя." % (
                    re.sub(r"^S\d+:", "", brand), SEASON_NAMES.get(season, season), FIELD_NAMES[field], float(value), float(pct_limit)))


def plan(conn, entries: Iterable[Tuple[str, str, Optional[float], Optional[float]]], current: Optional[dict], valid_from: str, today: str,
         pct_limit: float, now: str, author: str) -> int:
    """Plans (brand, season, small, large) from `valid_from` (after `today`). Only the fields whose value differs from `current` (what the
    form showed: the active settings with the working draft) are planned. A plan of the same field and day replaces the earlier one.
    Commits. The number of fields planned."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", valid_from or "") or valid_from <= today:
        raise ValueError("«Действует с»: для плана нужна дата позже сегодняшней.")
    check_limit(entries, pct_limit)
    shown = _values(current)
    rows = []
    for brand, season, small, large in entries:
        if small is None or large is None:
            continue
        key = "%s|%s" % (brand, season)
        for field, value in (("pct_small", small), ("pct_large", large)):
            value = float(value)
            if shown.get((key, field)) != value:
                rows.append((key, field, value))
    if not rows:
        return 0
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        active = json.loads(conn.execute("SELECT v.json FROM settings_active a JOIN settings_version v ON v.id = a.version_id").fetchone()[0])
        seed(conn, active.get("pricing") or {}, now)
        for key, field, value in rows:
            conn.execute("UPDATE brand_pricing_log SET status = 'cancelled', cancelled_at = ?, cancelled_by = ?, error = 'заменено новым планом'"
                         " WHERE status = 'planned' AND pkey = ? AND field = ? AND valid_from = ?", (now, author, key, field, valid_from))
            before = value_on(conn, active.get("pricing"), key, field, valid_from)
            conn.execute("INSERT INTO brand_pricing_log (pkey, field, old_value, new_value, valid_from, status, created, author, source)"
                         " VALUES (?,?,?,?,?,'planned',?,?,'panel')", (key, field, before, value, valid_from, now, author))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, "brand_pct_planned", json.dumps({"valid_from": valid_from, "fields": rows}, ensure_ascii=False)))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return len(rows)


def cancel(conn, row_id: int, now: str, author: str) -> dict:
    """Cancels one planned change (only a planned one: a made change is changed by a new one). Commits."""
    found = conn.execute("SELECT %s FROM brand_pricing_log WHERE id = ?" % COLUMNS, (row_id,)).fetchone()
    if found is None or found[6] != "planned":
        raise ValueError("Запланированное изменение не найдено: возможно, оно уже применено или отменено.")
    with conn:
        cur = conn.execute("UPDATE brand_pricing_log SET status = 'cancelled', cancelled_at = ?, cancelled_by = ? WHERE id = ? AND status = 'planned'",
                           (now, author, row_id))
        if cur.rowcount != 1:                  # applied (the hourly run) or cancelled by another in between
            raise ValueError("Запланированное изменение не найдено: возможно, оно уже применено или отменено.")
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, author, "brand_pct_plan_cancelled", json.dumps({"id": row_id, "pkey": found[1], "field": found[2],
                                                                           "value": found[4], "valid_from": found[5]}, ensure_ascii=False)))
    return _row(found)


def apply_due(conn, today: str, now: str) -> Optional[int]:
    """The planned changes whose day has come go into a new settings version (as «Применить» does, the clients' % follow). The working
    draft made on the old version is moved onto the new one: its own pending edits stay, the fields it did not touch take the planned
    value. Returns the new version id, None when nothing was due. On a refusal (a client's % out of range, the settings not valid)
    nothing is written but the reason on the rows; they are tried again on the next run."""
    from . import client_terms, settings_store
    from .config import settings_from_dict
    if not conn.execute("SELECT 1 FROM brand_pricing_log WHERE status = 'planned' AND valid_from <= ? LIMIT 1", (today,)).fetchone():
        return None
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        due = conn.execute("SELECT id, pkey, field, new_value, valid_from, author FROM brand_pricing_log WHERE status = 'planned'"
                           " AND valid_from <= ? ORDER BY valid_from, id", (today,)).fetchall()
        if not due:
            conn.rollback()
            return None
        active_id, raw = settings_store.get_active(conn)
        old_pricing = raw.get("pricing") or {}
        seed(conn, old_pricing, now)
        pricing = copy.deepcopy(old_pricing)
        applied, refused = [], []
        for rid, key, field, value, day, who in due:
            pricing.setdefault(key, {})[field] = float(value)
            applied.append((rid, key, field, value, day, who))
        for key in [k for k, r in pricing.items() if not all(f in r for f in FIELDS)]:    # a new brand planned with one % only
            pricing.pop(key)
            refused += [(a[0], "у бренда нет второго процента: план не применён") for a in applied if a[1] == key]
            applied = [a for a in applied if a[1] != key]
        error = ""
        vid = None
        if applied:
            merged = dict(raw, pricing=pricing)
            try:
                settings_from_dict(merged, enforce_pct_limit=False)
                client_terms.follow_check(conn, old_pricing, pricing, now, "план")
            except Exception as err:          # noqa: BLE001 — the reason goes on the rows; nothing of the settings is written
                error = str(err) or err.__class__.__name__
            if error:
                conn.rollback()
                with conn:
                    conn.executemany("UPDATE brand_pricing_log SET error = ? WHERE id = ? AND status = 'planned'",
                                     [(error[:300], a[0]) for a in applied] + [(e[1], e[0]) for e in refused])
                return None
            authors = sorted({a[5] for a in applied})
            vid = settings_store._insert_version(conn, merged, now, "план: " + ", ".join(authors),
                                                 "запланированные наценки брендов (%d)" % len(applied))
            conn.execute("UPDATE settings_active SET version_id = ? WHERE id = 1", (vid,))
            conn.execute("DELETE FROM app_state WHERE key = 'nav_pending_pairs'")
            old_values = _values(old_pricing)
            for rid, key, field, value, day, who in applied:
                conn.execute("UPDATE brand_pricing_log SET status = 'done', old_value = ?, applied_at = ?, error = '' WHERE id = ?",
                             (old_values.get((key, field)), now, rid))
                old_values[(key, field)] = float(value)
            _rebase_draft(conn, active_id, vid, old_pricing, pricing, applied)
            settings_store._audit(conn, now, "план", "brand_pct_plan_applied",
                                  {"from": active_id, "to": vid, "rows": [a[0] for a in applied]})
        for rid, reason in refused:               # never appliable (its pair cancelled): cancelled with the reason, not retried forever
            conn.execute("UPDATE brand_pricing_log SET status = 'cancelled', cancelled_at = ?, cancelled_by = 'план', error = ? WHERE id = ?"
                         " AND status = 'planned'", (now, reason, rid))
        conn.commit()
        return vid
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def _rebase_draft(conn, old_id: int, new_id: int, old_pricing: dict, new_pricing: dict, applied) -> None:
    """The working draft made on the old version goes onto the new one (no «Черновик устарел» for the owner over night): a field the
    draft did not touch takes the planned value, a field the draft changed keeps the draft's (pending) value."""
    from . import staging
    value = conn.execute("SELECT value FROM app_state WHERE key = ?", (staging.KEY,)).fetchone()
    if not value or not value[0]:
        return
    row = conn.execute("SELECT base_version, changes FROM draft WHERE id = ? AND status = 'open'", (int(value[0]),)).fetchone()
    if row is None or row[0] != old_id:
        return
    changes = json.loads(row[1])
    if isinstance(changes.get("pricing"), dict):
        old_values = _values(old_pricing)
        for _, key, field, _, _, _ in applied:
            rule = changes["pricing"].get(key)
            if not isinstance(rule, dict):
                changes["pricing"][key] = copy.deepcopy(new_pricing[key])
            elif _num(rule.get(field)) == old_values.get((key, field)):
                rule[field] = new_pricing[key][field]
    conn.execute("UPDATE draft SET base_version = ?, changes = ? WHERE id = ?",
                 (new_id, json.dumps(changes, ensure_ascii=False, sort_keys=True), int(value[0])))


class DatedPricing(dict):
    """The active pricing (a dict, as before) that also tells the pricing in force on a past day (`at`)."""

    def __init__(self, pricing: Optional[dict], rows: Iterable[tuple] = ()):
        super().__init__(pricing or {})
        self._rows: Dict[Tuple[str, str], List[tuple]] = {}
        for key, field, old, new, day, rid in rows:
            self._rows.setdefault((key, field), []).append((day or "", rid, old, new))
        for lst in self._rows.values():
            lst.sort()
        self._last = max((r[-1][0] for r in self._rows.values() if r), default="")
        self._cache: Dict[str, dict] = {}

    @property
    def has_changes(self) -> bool:
        """A change with a day is in the journal: a past day may have another pricing than now."""
        return bool(self._last)

    def at(self, day: Optional[str]) -> dict:
        """The pricing in force on `day` (an ISO day; None or '' — now). From the day of the last change on: the active one."""
        day = str(day or "")[:10]
        if not day or not self._rows or day >= self._last:
            return self
        if day in self._cache:
            return self._cache[day]
        out = copy.deepcopy(dict(self))
        for (key, field), rows in self._rows.items():
            before = [r for r in rows if r[0] <= day]
            value = before[-1][3] if before else rows[0][2]
            if value is None:
                if key in out:
                    out[key] = dict(out[key])
                    out[key].pop(field, None)
            else:
                out[key] = dict(out.get(key) or {}, **{field: float(value)})
        out = {k: v for k, v in out.items() if not isinstance(v, dict) or all(f in v for f in FIELDS)}
        self._cache[day] = out
        return out


def dated(conn, pricing: Optional[dict]) -> DatedPricing:
    rows = conn.execute("SELECT pkey, field, old_value, new_value, valid_from, id FROM brand_pricing_log WHERE status IN ('start', 'done')").fetchall()
    return DatedPricing(pricing, rows)
