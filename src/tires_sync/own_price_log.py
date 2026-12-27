"""«История цены» of a position (the owner 2026-12-10: «кто и когда поставил свою цену»).

Own prices live in the settings (price_overrides «<account>:<goods_id>»), and every change of the settings is a full copy in settings_version
(«Применить», a rollback, the planned brand percents...). The history of the own prices is read from those copies once and kept in
own_price_hist (filled forward from the last version read; nothing of the settings is changed here). Who typed a value into the working draft
is in the audit «own_price_draft» (from 2026-12-10 on; before that only who pressed «Применить» is known)."""
from __future__ import annotations

import json
from typing import Dict, Iterable, List, Optional

from . import store

STATE = "own_price_hist.version"      # app_state: the last settings_version read into own_price_hist
CHUNK = 100                           # versions read per transaction


def _parse(text) -> dict:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _dump(value) -> Optional[str]:
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value else None


def source_text(note: str) -> str:
    """What a settings_version's note says, in plain words."""
    note = note or ""
    if note.startswith("draft "):
        return "«Применить» черновика №%s" % note[6:]
    if note.startswith("rollback to "):
        return "Откат настроек к версии %s" % note[12:]
    if note.startswith("план:") or note.startswith("запланированные наценки"):
        return "Наценки брендов по дате («Действует с»)"
    if note == "initial":
        return "Начальные настройки"
    return note


def sync(conn) -> int:
    """Read the settings versions not read yet into own_price_hist: a row per key whose own price differs from the version before. The very
    first version's own prices are rows with was = NULL and source «Начальные настройки». Returns the rows written."""
    written = 0
    while True:
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            last = int(store.get_state(conn, STATE) or 0)
            rows = conn.execute("SELECT id, created, author, note, json_extract(json, '$.price_overrides') FROM settings_version"
                                " WHERE id > ? ORDER BY id LIMIT ?", (last, CHUNK)).fetchall()
            if not rows:
                conn.rollback()
                return written
            prev_row = conn.execute("SELECT json_extract(json, '$.price_overrides') FROM settings_version WHERE id <= ? ORDER BY id DESC"
                                    " LIMIT 1", (last,)).fetchone() if last else None
            prev = _parse(prev_row[0]) if prev_row else {}
            out = []
            for vid, created, author, note, text in rows:
                now = _parse(text)
                for key in sorted(set(prev) | set(now)):
                    if prev.get(key) == now.get(key):
                        continue
                    account, _, goods = key.partition(":")
                    out.append((key, goods, int(account) if account.isdigit() else 0, created, author, note or "", vid,
                                _dump(prev.get(key)), _dump(now.get(key))))
                prev = now
            conn.executemany("INSERT INTO own_price_hist (key, goods_id, account_id, at, author, note, version_id, was, now)"
                             " VALUES (?,?,?,?,?,?,?,?,?)", out)
            conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (STATE, str(rows[-1][0])))
            conn.commit()
            written += len(out)
        except BaseException:
            conn.rollback()
            raise


def _value(text) -> Optional[dict]:
    value = _parse(text)
    return value or None


def _row(r) -> dict:
    return {"key": r[0], "goods_id": r[1], "account_id": r[2], "at": r[3], "author": r[4], "note": r[5], "source": source_text(r[5]),
            "version_id": r[6], "was": _value(r[7]), "now": _value(r[8])}


COLS = "key, goods_id, account_id, at, author, note, version_id, was, now"


def of_goods(conn, goods_id: str) -> List[dict]:
    """Every change of the own prices of one position, oldest first (sync first)."""
    return [_row(r) for r in conn.execute("SELECT %s FROM own_price_hist WHERE goods_id = ? ORDER BY id" % COLS, (str(goods_id),))]


def last_set(conn, keys: Iterable[str]) -> Dict[str, dict]:
    """{key: the change that put the key's current value}: who and when, for the list «Своя цена ниже закупки»."""
    keys = sorted(set(keys))
    out = {}
    for n in range(0, len(keys), 500):
        part = keys[n:n + 500]
        for r in conn.execute("SELECT %s FROM own_price_hist WHERE id IN (SELECT MAX(id) FROM own_price_hist WHERE key IN (%s) GROUP BY key)"
                              % (COLS, ",".join("?" * len(part))), part):
            out[r[0]] = _row(r)
    return out


def started(conn) -> str:
    """When the settings history begins (the first version): before it nothing is known."""
    row = conn.execute("SELECT MIN(created) FROM settings_version").fetchone()
    return (row[0] if row else "") or ""


def drafters(conn, draft_id, goods_id: str) -> List[str]:
    """Who put an own price of `goods_id` into draft №`draft_id` (audit «own_price_draft», from 2026-12-10)."""
    names = []
    for author, detail in conn.execute("SELECT author, detail FROM audit WHERE action = 'own_price_draft' AND json_extract(detail, '$.draft') = ?",
                                       (int(draft_id),)):
        d = _parse(detail)
        if str(goods_id) in [str(g) for g in d.get("goods") or []]:
            if author not in names:
                names.append(author)
    return names


DRAFT_GOODS_MAX = 2000      # goods ids kept in one audit row «own_price_draft» (a press may take thousands)


def write_draft_audit(conn, now: str, author: str, page: str, goods: Iterable[str], value, accounts=None) -> None:
    """«Внесено в черновик»: who typed an own price (or took it off) and where; the draft number is the open one after the change."""
    from . import staging
    goods = sorted({str(g) for g in goods})
    draft = staging.summary(conn)["draft_id"]
    store.write_audit(conn, now, author, "own_price_draft", {
        "draft": draft, "page": page, "value": value, "accounts": sorted(accounts) if accounts else None,
        "goods": goods[:DRAFT_GOODS_MAX], "count": len(goods)})


def rollback_lines(old_po: dict, new_po: dict) -> List[dict]:
    """The own prices a rollback changes: [{"key", "was", "now"}]."""
    old_po, new_po = old_po or {}, new_po or {}
    return [{"key": k, "was": old_po.get(k), "now": new_po.get(k)} for k in sorted(set(old_po) | set(new_po)) if old_po.get(k) != new_po.get(k)]


def below_gap(cost, values) -> int:
    """How many rubles the lowest of the own prices `values` ({"price": n} / {"pct": x}) is under the purchase `cost` (today's supplier
    price, as «Применить» asks it); 0 when none is under it or the purchase is unknown."""
    from .pricing import own_price
    cost = float(cost or 0)
    if cost <= 0:
        return 0
    gap = 0.0
    for value in values:
        if not value:
            continue
        kind = "price" if "price" in value else "pct"
        price = own_price(cost, (kind, float(value[kind])))
        if price is not None and price < cost:
            gap = max(gap, cost - price)
    return int(round(gap))


def below_text(gap: int, sum_shown: bool = True) -> str:
    """`sum_shown` False: who may not see the purchase gets no gap (the price typed + the gap = the purchase, 2026-12-27)."""
    if not sum_shown:
        return "Цена ниже закупки — уверены? Отметьте «Да, ниже закупки» и сохраните ещё раз."
    return "Цена ниже закупки на %s ₽ — уверены? Отметьте «Да, ниже закупки» и сохраните ещё раз." % "{:,}".format(gap).replace(",", " ")
