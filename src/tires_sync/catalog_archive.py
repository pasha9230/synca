"""The permanent base of catalog positions. The unload of the supplier shows only what he has today; a position he took away must not vanish from our
catalog with its name, size, photo and price. Every cycle writes what the unload has and marks what it no longer has. Display only, but for one thing: a position
the supplier has no more with «Свой остаток (ОТХ)» and an own price goes to Avito from its row here (last_offer, sync.plan_decisions)."""
from __future__ import annotations

import dataclasses
import json
import re
from typing import List, Tuple

from . import connections, store

from .models import Offer, Season

MIN_KNOWN_FOR_GUARD = 20          # a supplier with fewer known positions is judged by "nothing came" only
MAX_DROP = 0.5                    # more than this share of a supplier's known positions gone at once is not believed...
BELIEVE_AFTER = 18                # ...until it has been so in this many cycles in a row (the end of a season, a renumbering): then they are marked;
                                  # about 18 hours with the cycle every hour (2026-10-20; it was 3 cycles of 6 hours)
HISTORY_SINCE = "supplier_price_history_since"   # app_state: the cycle the history of the supplier's prices is kept from (the owner 2026-11-05)
HISTORY_SHOWN = 20                # the card lists this many latest changes


def _supplier(goods_id: str) -> int:
    match = re.match(r"s(\d+)-", goods_id or "")
    return int(match.group(1)) if match else 1


def _dump(offer: Offer) -> str:
    data = dataclasses.asdict(offer)
    data["season"] = offer.season.value
    return json.dumps(data, ensure_ascii=False)


def _load(text: str) -> Offer:
    data = json.loads(text)
    data["season"] = Season(data["season"])
    known = {f.name for f in dataclasses.fields(Offer)}
    return Offer(**{k: v for k, v in data.items() if k in known})


def _set_streak(conn, key: str, value: int) -> None:
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (key, str(value)))        # no commit of its own: record() commits once at the end


def record(conn, parsed, now: str) -> dict:
    """Write the positions of the unload and mark those that are no longer in it. Returns counts and the suppliers whose drop was not believed."""
    stats = {"seen": 0, "gone": 0, "returned": 0, "suspicious": [], "believed": [], "streak": {}}
    returned = {r[0] for r in conn.execute("SELECT goods_id FROM catalog_item WHERE gone_since != ''")} & set(parsed.offers)
    record_prices(conn, parsed.offers, now)
    for goods_id, offer in parsed.offers.items():
        conn.execute(
            "INSERT INTO catalog_item (goods_id, supplier_id, data, first_seen, last_seen, last_stock, last_price, gone_since) VALUES (?,?,?,?,?,?,?, '') "
            "ON CONFLICT(goods_id) DO UPDATE SET data = excluded.data, last_seen = excluded.last_seen, last_stock = excluded.last_stock, "
            "last_price = excluded.last_price, gone_since = ''",
            (goods_id, _supplier(goods_id), _dump(offer), now, now, int(offer.stock), float(offer.base_price)))
        stats["seen"] += 1
    stats["returned"] = len(returned)
    present_now = {}
    for goods_id in parsed.offers:
        present_now.setdefault(_supplier(goods_id), set()).add(goods_id)
    known = {}
    for goods_id, supplier in conn.execute("SELECT goods_id, supplier_id FROM catalog_item WHERE gone_since = ''"):
        known.setdefault(supplier, set()).add(goods_id)
    for supplier, ids in known.items():
        if supplier in getattr(parsed, "unavailable", ()):
            continue                                          # his unload was not usable this time: nobody is marked
        key = "catalog_archive_suspect_%d" % supplier
        missing = ids - set(parsed.offers) - set(getattr(parsed, "issues", {}))      # a position the supplier still sends but with a broken field is not gone
        if not missing:
            _set_streak(conn, key, 0)
            continue
        if not present_now.get(supplier):
            continue                                          # nothing of this supplier came at all: a broken file, not an empty shop
        if len(ids) >= MIN_KNOWN_FOR_GUARD and len(missing) / len(ids) > MAX_DROP:
            streak = int(store.get_state(conn, key) or "0") + 1
            if streak < BELIEVE_AFTER:
                _set_streak(conn, key, streak)
                stats["suspicious"].append(supplier)
                stats["streak"][supplier] = streak
                continue
            stats["believed"].append(supplier)                # the same collapse in several cycles in a row: it is real
        _set_streak(conn, key, 0)
        conn.executemany("UPDATE catalog_item SET gone_since = ? WHERE goods_id = ? AND gone_since = ''", [(now, g) for g in missing])
        stats["gone"] += len(missing)
    conn.commit()
    return stats


def not_off(conn) -> str:
    """The SQL condition on catalog_item that leaves out the positions of the suppliers switched off (connections.suppliers_off): the
    catalog, the search and the lists never show them; what an existing order reads by its id (last_offer, item_info) stays."""
    off = connections.suppliers_off(conn)
    return " AND supplier_id NOT IN (%s)" % ",".join(str(int(i)) for i in sorted(off)) if off else ""


def gone_offer(conn, goods_id: str):
    """One position the supplier took away, by its id (the offer as it was, stock 0), or None (a supplier switched off: None too)."""
    row = conn.execute("SELECT data FROM catalog_item WHERE goods_id = ? AND gone_since != ''" + not_off(conn), (goods_id,)).fetchone()
    if row is None:
        return None
    try:
        return dataclasses.replace(_load(row[0]), stock=0)
    except Exception:
        return None


def last_offer(conn, goods_id: str):
    """The position as the unload last had it (taken away or not), stock 0, or None."""
    row = conn.execute("SELECT data FROM catalog_item WHERE goods_id = ?", (goods_id,)).fetchone()
    if row is None:
        return None
    try:
        return dataclasses.replace(_load(row[0]), stock=0)
    except Exception:
        return None


def item_info(conn, goods_id: str):
    """What the archive knows of one position (taken away or not): its dates, the last stock and purchase price seen, or None."""
    row = conn.execute("SELECT first_seen, last_seen, last_stock, last_price, gone_since FROM catalog_item WHERE goods_id = ?", (goods_id,)).fetchone()
    if row is None:
        return None
    return {"first_seen": row[0], "last_seen": row[1], "last_stock": row[2], "last_price": row[3], "gone_since": row[4]}


def by_name(conn, name: str) -> List[Tuple[Offer, dict]]:
    """The positions of the base (taken away or not) whose supplier's name (name or name_orig) is exactly `name`, case and extra spaces aside:
    the offer as the unload last had it (stock 0) and what item_info knows. A scan of the base: only for one press, never in a loop."""
    wanted = same_name(name)
    if not wanted:
        return []
    out = []
    for goods_id, data, first, last, stock, price, gone in conn.execute(
            "SELECT goods_id, data, first_seen, last_seen, last_stock, last_price, gone_since FROM catalog_item WHERE 1" + not_off(conn) +
            " ORDER BY goods_id"):
        try:
            offer = _load(data)
        except Exception:                                    # a row of an older shape of Offer is skipped
            continue
        if wanted not in (same_name(offer.name), same_name(offer.name_orig)):
            continue
        out.append((dataclasses.replace(offer, stock=0),
                    {"first_seen": first, "last_seen": last, "last_stock": stock, "last_price": price, "gone_since": gone}))
    return out


def same_name(text) -> str:
    """A supplier's name as names are compared: lower case, spaces collapsed."""
    return " ".join(str(text or "").split()).lower()


def gone_offers(conn) -> List[Tuple[Offer, dict]]:
    """The positions the supplier took away: the offer as it was (stock 0) and what is known about it."""
    out = []
    for data, first, last, stock, price, gone in conn.execute(
            "SELECT data, first_seen, last_seen, last_stock, last_price, gone_since FROM catalog_item WHERE gone_since != ''" + not_off(conn) +
            " ORDER BY goods_id"):
        try:
            offer = dataclasses.replace(_load(data), stock=0)
        except Exception:                                    # a row written by an older shape of Offer must not take the catalog page down
            continue
        out.append((offer, {"gone_since": gone, "last_stock": stock, "last_price": price, "last_seen": last, "first_seen": first}))
    return out


def record_prices(conn, offers, now: str) -> int:
    """The history of the supplier's purchase prices (the owner 2026-11-05: of every supplier, also 4tochki shown for viewing only): a row only
    when the purchase changed from the last known one; an unknown purchase (0) is never written and never the last known one. The very first
    call only remembers. No commit of its own (the caller commits). Returns the rows written."""
    since = store.get_state(conn, HISTORY_SINCE)
    known = {g: p for g, p in ((g, round(float(o.base_price or 0), 2)) for g, o in offers.items()) if p > 0}
    if not known:
        return 0                                                  # a cycle with nothing usable is no start of the history
    last = {}
    ids = list(known)
    for n in range(0, len(ids), 500):
        chunk = ids[n:n + 500]
        last.update(conn.execute("SELECT goods_id, price FROM supplier_price_last WHERE goods_id IN (%s)" % ",".join("?" * len(chunk)), chunk))
    changes = [(now, g, last[g], p) for g, p in known.items() if since and g in last and last[g] != p]
    conn.executemany("INSERT INTO supplier_price_change (at, goods_id, was, price) VALUES (?,?,?,?)", changes)
    conn.executemany("INSERT INTO supplier_price_last (goods_id, price, since) VALUES (?,?,?) "
                     "ON CONFLICT(goods_id) DO UPDATE SET price = excluded.price",      # «since»: the first cycle that saw the position
                     [(g, p, now) for g, p in known.items() if last.get(g) != p])
    if not since:
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (HISTORY_SINCE, now))
    return len(changes)


def price_tracked(conn, goods_id: str) -> bool:
    """The cycle keeps the history of this position's purchase (it saw a known purchase of it)."""
    return conn.execute("SELECT 1 FROM supplier_price_last WHERE goods_id = ?", (goods_id,)).fetchone() is not None


def price_history(conn, goods_id: str, limit: int = HISTORY_SHOWN):
    """The latest changes of the supplier's purchase price of one position, newest first ({"at", "was", "price"}), and the cycle the history
    of this position is kept from: the first one that saw a known purchase of it ("" while none did). Only a change is a row; there is no history before that cycle (the owner 2026-11-05)."""
    rows = [{"at": at, "was": was, "price": price} for at, was, price in conn.execute(
        "SELECT at, was, price FROM supplier_price_change WHERE goods_id = ? ORDER BY id DESC LIMIT ?", (goods_id, int(limit)))]
    seen = conn.execute("SELECT since FROM supplier_price_last WHERE goods_id = ?", (goods_id,)).fetchone()
    return rows, (seen[0] if seen else "") or ""
