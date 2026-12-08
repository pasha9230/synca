"""«Бренды» of an Avito account (the owner 2026-12-07): which brands of the general «Настройки → Бренды» go to this account's feed.

No row in account_brand_off: the account carries every brand, the feed is as before. A brand switched off here joins the general
excluded brands for this account only (connections.effective_settings), so the general switch-off stays above it and the positions
lying «На ОТХ» stay, as with the general exclusion (filters.exclusion_reason, on_oth). Keys are the feed's brand keys: «S<N>:KEY» for
an additional supplier, as staging.set_brand_excluded writes them."""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, Iterable, List, Set

from . import store

AUDIT = "account_brands"


def off(conn, account_id: int) -> Set[str]:
    """Kept in channel_off («Каналы продаж», channels.py, block «brands» of «avito:<id>»); account_brand_off is written alongside for a
    rollback of the code."""
    return {r[0] for r in conn.execute("SELECT value FROM channel_off WHERE channel = ? AND block = 'brands'", ("avito:%d" % account_id,))}


def off_by_account(conn) -> Dict[int, Set[str]]:
    out: Dict[int, Set[str]] = {}
    for channel, key in conn.execute("SELECT channel, value FROM channel_off WHERE block = 'brands' AND channel LIKE 'avito:%'"):
        out.setdefault(int(channel[6:]), set()).add(key)
    return out


def set_off(conn, account_id: int, keys: Iterable[str], now: str, author: str) -> dict:
    """Make `keys` the brands this account does not carry; one journal line per brand that changed. Returns {"off": [...], "on": [...]}."""
    new = {str(k) for k in keys if str(k).strip()}
    old = off(conn, account_id)
    gone, came = sorted(new - old), sorted(old - new)
    channel = "avito:%d" % account_id
    for key in gone:
        conn.execute("INSERT OR IGNORE INTO channel_off (channel, block, value) VALUES (?,'brands',?)", (channel, key))
        conn.execute("INSERT OR IGNORE INTO account_brand_off (account_id, brand_key) VALUES (?,?)", (account_id, key))
        store.write_audit(conn, now, author, AUDIT, {"account_id": account_id, "brand": key, "on": False})
    for key in came:
        conn.execute("DELETE FROM channel_off WHERE channel = ? AND block = 'brands' AND value = ?", (channel, key))
        conn.execute("DELETE FROM account_brand_off WHERE account_id = ? AND brand_key = ?", (account_id, key))
        store.write_audit(conn, now, author, AUDIT, {"account_id": account_id, "brand": key, "on": True})
    return {"off": gone, "on": came}


def label(key: str, suppliers: Dict[int, str]) -> str:
    """«KUMHO» for the first supplier; «KUMHO (Поставщик 2)» for an additional one."""
    found = re.match(r"S(\d+):(.*)$", key)
    if not found:
        return key
    return "%s (%s)" % (found.group(2), suppliers.get(int(found.group(1)), "поставщик %s" % found.group(1)))


def general_brands(settings) -> Set[str]:
    """Brands the general «Бренды» publish: some season switched on and not excluded."""
    return {b for b, _season in settings.enabled} - set(settings.excluded_brands)


def _brand_of(conn, parsed, goods_id: str) -> str:
    offer = (getattr(parsed, "offers", None) or {}).get(goods_id)
    if offer is not None:
        return offer.brand_key
    row = conn.execute("SELECT brand_key FROM seen_goods WHERE goods_id = ?", (re.sub(r"-x\d+$", "", goods_id),)).fetchone()
    return row[0] if row else ""


def rows(conn, account_id: int, settings, parsed, suppliers: Dict[int, str]) -> List[dict]:
    """The tab «Бренды»: every brand of the general «Бренды», whether this account carries it, the supplier's positions of it and the
    account's ads of it now."""
    mine = off(conn, account_id)
    positions = Counter(o.brand_key for o in (getattr(parsed, "offers", None) or {}).values())
    placed = Counter(_brand_of(conn, parsed, gid) for gid in store.load_published(conn, account_id))
    keys = general_brands(settings)
    return [{"key": k, "label": label(k, suppliers), "on": k not in mine, "positions": positions.get(k, 0), "placed": placed.get(k, 0)}
            for k in sorted(keys, key=lambda k: (-positions.get(k, 0), label(k, suppliers)))]


def accounts_note(conn, accounts: List[dict], names: Dict[int, str]) -> Dict[str, str]:
    """For the general «Бренды»: {brand key: «только: Аккаунт 1»} for a brand some feed account does not carry (none when all carry it)."""
    ids = [a["id"] for a in accounts]
    by_account = off_by_account(conn)
    keys = set().union(*[by_account.get(a, set()) for a in ids]) if ids else set()
    out = {}
    for key in keys:
        carry = [names.get(a, str(a)) for a in ids if key not in by_account.get(a, set())]
        out[key] = ("только: " + ", ".join(carry)) if carry else "ни на одном аккаунте"
    return out


def selection(general: Set[str], old_off: Set[str], checked: Iterable[str]) -> Set[str]:
    """The new switched-off set from the form: brands of the list not checked are off; brands not in the list keep their state."""
    checked = set(checked)
    return (set(old_off) - set(general)) | {k for k in general if k not in checked}


def preview(conn, account_id: int, settings, parsed, ref, new_off: Set[str], today, now=None, after_eff=None, before_eff=None) -> dict:
    """«Было → станет» of a new choice: the positions of this account the next cycle would take off and put on, by brand, judged by
    the cycle's own decisions with the account's settings now and with the new choice. Writes nothing.
    `warning`: the cycle's checks would stop this account's publication (the feed shrinks more than by half, or empties).
    `after_eff` / `before_eff` («Каналы продаж», channels.py): the account's settings with a new choice of every block and of the prices
    (then `new_off` is not read); `prices`: the positions whose price in the feed changes (count, the smallest and the largest change,
    examples)."""
    import dataclasses

    from . import connections
    from .cycle import pass_removals_lately
    from .feed import FeedCheckError, check_feed
    from .models import Action
    from .publishing import expected_for
    from .sync import plan_decisions

    if before_eff is None:
        before_eff = connections.effective_settings(conn, account_id, settings)
    if after_eff is None:
        after_eff = dataclasses.replace(before_eff, excluded_brands=frozenset(set(settings.excluded_brands) | set(new_off)))
    removed_before = pass_removals_lately(conn, account_id)
    published, _ev, ds_before = plan_decisions(conn, parsed, ref, before_eff, account_id, today, now=now, removed_before=removed_before)
    _published, _ev2, ds_after = plan_decisions(conn, parsed, ref, after_eff, account_id, today, now=now, removed_before=removed_before)
    was = {d.goods_id: d for d in ds_before.decisions}
    gone, came = Counter(), Counter()
    gone_ads = 0
    twins = {r[0] for r in conn.execute("SELECT goods_id FROM published_state WHERE account_id = ? AND snapshot4 IS NOT NULL", (account_id,))}
    for d in ds_after.decisions:
        old = was.get(d.goods_id)
        if d.action is Action.REMOVE and d.goods_id in published and (old is None or old.action is not Action.REMOVE):
            gone[_brand_of(conn, parsed, d.goods_id)] += 1
            gone_ads += 1 + (1 if after_eff.pack4 and d.goods_id in twins else 0)
        elif d.action is Action.PUBLISH and (old is None or old.action is not Action.PUBLISH):
            came[_brand_of(conn, parsed, d.goods_id)] += 1
    before_ads = store.count_published_ads(conn, account_id, twins=after_eff.pack4)
    after_ads = max(0, before_ads - gone_ads + sum(came.values()))
    warning = ""
    try:
        if before_ads:
            check_feed(after_ads, before_ads, allow_shrink=after_eff.allow_mass_removal, expected_removals=expected_for(conn, settings))
    except FeedCheckError as err:
        warning = ("В фиде аккаунта не останется объявлений: цикл не опубликует такой фид." if "empty" in str(err) else
                   "Фид аккаунта сократится более чем вдвое (%d → %d): проверка перед публикацией остановит этот аккаунт. "
                   "Выключайте бренды частями (по циклу на часть) или разрешите массовое снятие в настройках." % (before_ads, after_ads))
    if ds_after.guard_tripped and not ds_before.guard_tripped:
        warning = (warning + " " if warning else "") + "Сработает защита от массового снятия: часть объявлений останется до решения."
    suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
    live = (Action.PUBLISH, Action.UPDATE, Action.KEEP)
    moves = []
    for d in ds_after.decisions:
        old = was.get(d.goods_id)
        if old is not None and d.action in live and old.action in live and d.price and old.price and d.price != old.price:
            offer = (getattr(parsed, "offers", None) or {}).get(d.goods_id)
            moves.append({"name": getattr(offer, "name", d.goods_id), "was": int(old.price), "now": int(d.price),
                          "diff": int(d.price) - int(old.price)})
    moves.sort(key=lambda m: -abs(m["diff"]))
    prices = {"count": len(moves), "min": min((m["diff"] for m in moves), default=0), "max": max((m["diff"] for m in moves), default=0),
              "examples": moves[:5]}
    return {"gone": sum(gone.values()), "came": sum(came.values()), "before_ads": before_ads, "after_ads": after_ads, "warning": warning,
            "prices": prices,
            "by_brand": [{"label": label(k, suppliers), "gone": gone.get(k, 0), "came": came.get(k, 0)}
                         for k in sorted(set(gone) | set(came), key=lambda k: label(k, suppliers))]}
