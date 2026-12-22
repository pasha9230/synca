"""Своя цена с окончанием (the owner 2026-12-10): an own price of a position may end by itself «до даты» and/or «пока не закончится
текущий остаток поставщика» (the supplier's stock of it is 0, or it is gone from the unload). When it ends, the price comes back to the
count by the settings: a new settings version without that own price (the working draft is moved onto it, as the planned brand % do:
brand_history.apply_due), a line in the journal and in the bell of the owners.

An end belongs to the value it was set with (own_price_end.value): the own price changed by hand since — the end is closed without
touching anything («цена изменена вручную»). While the value waits in the working draft, the end waits too."""
from __future__ import annotations

import copy
import json
from datetime import date
from typing import Dict, Iterable, List, Optional

from . import store


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def set_end(conn, key: str, value: dict, until_day: str, until_stock: bool, now: str, author: str, source: str,
            prev: Optional[dict] = None) -> None:
    """The end of the own price `value` of `key` («<account>:<goods_id>»); none (no day, no stock) takes the end off. `prev`: the own price
    that comes back when it ends (a sale over an own price: «возвращается прежняя цена»), none — the count by the settings. No commit."""
    conn.execute("UPDATE own_price_end SET ended_at = ?, ended_why = 'заменено новым условием' WHERE key = ? AND ended_at = ''", (now, key))
    if until_day or until_stock:
        conn.execute("INSERT INTO own_price_end (key, goods_id, value, until_day, until_stock, created, author, source, prev)"
                     " VALUES (?,?,?,?,?,?,?,?,?)", (key, key.partition(":")[2], _dump(value), until_day or "", 1 if until_stock else 0, now,
                                                    author, source, _dump(prev) if prev else ""))


def ends_of(conn, goods_id: str) -> List[dict]:
    cols = ("id", "key", "value", "until_day", "until_stock", "created", "author", "source", "ended_at", "ended_why")
    return [dict(zip(cols, r), value=json.loads(r[2])) for r in conn.execute(
        "SELECT %s FROM own_price_end WHERE goods_id = ? ORDER BY id DESC" % ", ".join(cols), (str(goods_id),))]


def open_ends(conn) -> Dict[str, dict]:
    cols = ("id", "key", "goods_id", "value", "until_day", "until_stock", "created", "author", "source", "prev")
    return {r[1]: dict(zip(cols, r), value=json.loads(r[3]), prev=json.loads(r[9]) if r[9] else None) for r in conn.execute(
        "SELECT %s FROM own_price_end WHERE ended_at = '' ORDER BY id" % ", ".join(cols))}


def end_text(e: dict) -> str:
    parts = []
    if e.get("until_day"):
        parts.append("до %s" % ".".join(reversed(e["until_day"].split("-"))))
    if e.get("until_stock"):
        parts.append("пока не закончится остаток поставщика")
    return " и ".join(parts)


# --- a change of the own prices outside the working draft ------------------------------------------------------------------------

def _rebase(conn, old_id: int, new_id: int, old_po: dict, new_po: dict) -> None:
    """The working draft made on the old version goes onto the new one: an own price the draft did not touch takes the new value."""
    from . import staging
    value = conn.execute("SELECT value FROM app_state WHERE key = ?", (staging.KEY,)).fetchone()
    if not value or not value[0]:
        return
    row = conn.execute("SELECT base_version, changes FROM draft WHERE id = ? AND status = 'open'", (int(value[0]),)).fetchone()
    if row is None or row[0] != old_id:
        return
    changes = json.loads(row[1])
    draft_po = changes.get("price_overrides")
    if isinstance(draft_po, dict):
        for key in set(old_po) | set(new_po):
            if old_po.get(key) == new_po.get(key) or draft_po.get(key) != old_po.get(key):
                continue                                         # the draft's own edit of it stays
            if new_po.get(key) is None:
                draft_po.pop(key, None)
            else:
                draft_po[key] = copy.deepcopy(new_po[key])
    conn.execute("UPDATE draft SET base_version = ?, changes = ? WHERE id = ?", (new_id, _dump(changes), int(value[0])))


def change_prices(conn, change: Dict[str, Optional[dict]], now: str, author: str, note: str) -> Optional[int]:
    """Own prices set ({"price": n} / {"pct": x}) or taken off (None) in a new settings version at once, inside the caller's transaction
    or one of its own; the working draft is moved onto it. None: nothing changed."""
    from . import settings_store
    from .config import settings_from_dict
    active_id, raw = settings_store.get_active(conn)
    old_po = raw.get("price_overrides") or {}
    new_po = copy.deepcopy(old_po)
    for key, value in change.items():
        if value is None:
            new_po.pop(key, None)
        else:
            new_po[key] = dict(value)
    if new_po == old_po:
        return None
    merged = dict(raw, price_overrides=new_po)
    settings_from_dict(merged, enforce_pct_limit=False)
    vid = settings_store._insert_version(conn, merged, now, author, note)
    conn.execute("UPDATE settings_active SET version_id = ? WHERE id = 1", (vid,))
    _rebase(conn, active_id, vid, old_po, new_po)
    settings_store._audit(conn, now, author, "own_price_auto", {"from": active_id, "to": vid, "note": note, "changes": [
        {"key": k, "was": old_po.get(k), "now": new_po.get(k)} for k in sorted(set(old_po) | set(new_po)) if old_po.get(k) != new_po.get(k)][:2000]})
    return vid


def set_prices(conn, prices: Dict[str, dict], now: str, author: str, note: str, until_day: str = "", until_stock: bool = False,
               source: str = "", keep_prev: bool = False) -> Optional[int]:
    """Own prices with their end, applied at once (the caller showed «было → станет» and was confirmed): one transaction. `keep_prev`:
    the own price before comes back when the end comes (else the count by the settings)."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        from .settings_store import get_active
        before = get_active(conn)[1].get("price_overrides") or {}
        vid = change_prices(conn, prices, now, author, note)
        for key, value in prices.items():
            set_end(conn, key, value, until_day, until_stock, now, author, source, prev=before.get(key) if keep_prev else None)
        conn.commit()
        return vid
    except BaseException:
        conn.rollback()
        raise


# --- the check of every cycle --------------------------------------------------------------------------------------------------------

def _supplier_of(goods_id: str) -> int:
    """The supplier of a goods id: «s<N>-…» of a second supplier, else the first (as the merged unload names them)."""
    if goods_id.startswith("s") and "-" in goods_id and goods_id[1:goods_id.index("-")].isdigit():
        return int(goods_id[1:goods_id.index("-")])
    return 1


def due(conn, offers: Dict[str, object], unavailable: Iterable[int], today: str) -> Dict[str, str]:
    """{key: why} of the open ends that come now. A position gone from the unload of a supplier that was not read this time is not «gone»."""
    off = {int(s) for s in unavailable or ()}
    out = {}
    for key, e in open_ends(conn).items():
        gid = e["goods_id"]
        if e["until_day"] and today > e["until_day"]:
            out[key] = "срок до %s прошёл" % ".".join(reversed(e["until_day"].split("-")))
        elif e["until_stock"]:
            why = gone_or_empty(gid, offers, off)
            if why:
                out[key] = why
    return out


def gone_or_empty(goods_id: str, offers: Dict[str, object], off: set) -> str:
    """Why the supplier's stock of a position ended (0, or gone from an unload that was read), "" — it did not."""
    offer = offers.get(goods_id)
    if offer is None:
        return "позиция ушла из выгрузки поставщика" if _supplier_of(goods_id) not in off else ""
    return "остаток поставщика 0" if int(getattr(offer, "stock", 0) or 0) <= 0 else ""


def sales_due(conn, offers: Dict[str, object], unavailable: Iterable[int]) -> Dict[str, str]:
    """{goods_id: why} of the supplier's sales whose stock ended (the sale itself, whatever its own price is: «оставить свою цену» too)."""
    from . import supplier_sale
    off = {int(s) for s in unavailable or ()}
    out = {}
    stock_bound = {r[0] for r in conn.execute("SELECT DISTINCT goods_id FROM supplier_sale WHERE cancelled_at = '' AND ended_day = ''"
                                               " AND until_stock = 1")}
    for gid in sorted(supplier_sale.active_ids(conn) & stock_bound):
        why = gone_or_empty(gid, offers, off)
        if why:
            out[gid] = why
    return out


SALE_SOURCE = "распродажа поставщика"          # own_price_end.source of the own prices supplier_sale.apply sets
START_SOLD = "остаток со старта распродажи продан"
NEW_BATCH = "пришла новая партия"


def start_stock_due(conn, offers: Dict[str, object], unavailable: Iterable[int]) -> tuple:
    """«Пока есть остаток» holds only for the stock the sale started with (the owner 2026-12-22): ({goods_id: why} of the sales whose
    start stock is sold — the falls of the supplier's stock the cycles saw, added up, reach it — or whose stock is above it now (a new
    batch came, even if no cycle saw 0), [(stock_seen, stock_sold, id)] to write). A sale without its start stock (stock_at_start 0, the
    old ones) and a position not in the unload are left to gone_or_empty."""
    out, updates = {}, []
    for sid, gid, start, seen, sold in conn.execute(
            "SELECT id, goods_id, stock_at_start, stock_seen, stock_sold FROM supplier_sale WHERE cancelled_at = '' AND ended_day = ''"
            " AND until_stock = 1 AND stock_at_start > 0 ORDER BY id").fetchall():
        offer = offers.get(gid)
        if offer is None:
            continue
        stock = int(getattr(offer, "stock", 0) or 0)
        last = start if seen is None or seen < 0 else seen
        total = (sold or 0) + max(0, last - stock)
        if stock != seen or total != sold:
            updates.append((stock, total, sid))
        sold = total
        if stock > start:
            out[gid] = NEW_BATCH
        elif sold >= start:
            out.setdefault(gid, START_SOLD)
    return out, updates


def run(conn, offers: Dict[str, object], unavailable: Iterable[int], now: str, today: Optional[str] = None, tell=None) -> List[str]:
    """The ends that came: the own prices off (one settings version), the ends closed; the supplier's sales whose stock ended closed (the
    purchase is the unload's again from the next day); the journal and the bell. An end whose own price was changed by hand is only
    closed. Returns the lines told."""
    from . import settings_store, supplier_sale
    today = today or date.today().isoformat()
    fired = due(conn, offers, unavailable, today)
    sales = sales_due(conn, offers, unavailable)
    by_start, seen = start_stock_due(conn, offers, unavailable)
    active = supplier_sale.active_ids(conn)
    for gid, why in by_start.items():
        if gid in active:
            sales.setdefault(gid, why)
    if by_start:                                  # the sale's own price (not one set by hand) ends with it
        for key, e in open_ends(conn).items():
            if e["goods_id"] in by_start and e["goods_id"] in sales and e["until_stock"] and e["source"] == SALE_SOURCE:
                fired.setdefault(key, sales[e["goods_id"]])
    if not fired and not sales and not seen:
        return []
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.executemany("UPDATE supplier_sale SET stock_seen = ?, stock_sold = ? WHERE id = ?", seen)
        ends = open_ends(conn)
        raw = settings_store.get_active(conn)[1]
        po = raw.get("price_overrides") or {}
        draft = _draft_po(conn)
        change, lines, closed, waiting = {}, [], [], set()
        for key, why in sorted(fired.items()):
            e = ends.get(key)
            if e is None:
                continue
            if po.get(key) == e["value"]:
                change[key] = e["prev"]
                lines.append("%s — %s: своя цена %s снята, %s" % (_label(offers, e["goods_id"], key), why, _text(e["value"]),
                                                                   "вернулась прежняя %s" % _text(e["prev"]) if e["prev"] else "цена снова по настройкам"))
                closed.append((now, why, e["id"]))
            elif draft.get(key) == e["value"]:
                if e["goods_id"] in by_start:
                    waiting.add(e["goods_id"])            # the sale waits with its own price: no cycle after this one would end it
                continue                                          # still waiting for «Применить»: the end waits too
            else:
                closed.append((now, "цена изменена вручную — условие не применено", e["id"]))
        vid = change_prices(conn, change, now, "система", "своя цена закончилась (%d)" % len(change)) if change else None
        conn.executemany("UPDATE own_price_end SET ended_at = ?, ended_why = ? WHERE id = ?", closed)
        for gid, why in sales.items():
            if gid in waiting:
                continue
            if supplier_sale.end_sales(conn, [gid], today, why):
                lines.append("%s — %s: распродажа поставщика закончилась, закупка снова по выгрузке" % (_name(offers, gid), why))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if lines:
        text = "Своя цена или распродажа закончилась (%d):\n%s" % (len(lines), "\n".join(lines[:30]) + ("\nи ещё %d" % (len(lines) - 30) if len(lines) > 30 else ""))
        store.write_audit(conn, now, "система", "own_price_ended", {"version": vid, "lines": lines[:500]})
        if tell is not None:
            tell(text)
    return lines


def _draft_po(conn) -> dict:
    from . import staging
    try:
        summary = staging.summary(conn)
    except Exception:
        return {}
    return (summary.get("changes") or {}).get("price_overrides") or {}


def _name(offers, goods_id) -> str:
    offer = offers.get(goods_id)
    return "%s (%s)" % (offer.name_orig or offer.name, offer.code) if offer is not None else goods_id


def _label(offers, goods_id, key) -> str:
    return "аккаунт %s · %s" % (key.partition(":")[0], _name(offers, goods_id))


def _text(value) -> str:
    if "price" in value:
        return "%s ₽" % "{:,}".format(int(value["price"])).replace(",", " ")
    return ("%+g %% к закупке" % float(value["pct"])).replace(".", ",")
