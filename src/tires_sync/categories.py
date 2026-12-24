"""«Категории товаров» (the owner 2026-12-17, макет 3 «Категории»): two tables of switches.

1. «Что берём у поставщиков» — category × supplier (category_supplier). No row: the category's default (`default_on`): the categories
   the panel sold before this page are on, so nothing changes until the owner switches something off; a category a supplier starts sending
   later is added here with default_on False — it comes «новая» and switched off, nothing of it goes on sale by itself.
2. «Куда продаём» — category × channel of «Каналы продаж», kept in channel_off of that channel (block «sections», the block «Разделы
   поставщика» of before): «tires» — every tyre off (the switch «Шины» of the channel's page, as before), «passenger» / «truck» — only the
   passenger / the commercial «C» tyres off, «wheels» — the discs off (the main Avito account, where they are on by default). A category
   that is off by default in a channel is switched on by the block «cat_on»: the discs of every channel but the main Avito account (the
   owner 2026-12-17 for the client's panel, 2026-12-24 for every Avito account, the site and the added channels) — off until switched on.
   The channel's own page («Бренды и условия → Разделы поставщика») writes the very same blocks (one flag, two places).

A category goes to a channel only when it is on in both tables (channels.section_blocked). A category off in a channel takes its positions
off that channel «На ОТХ» too (as «Разделы → Шины» did); a category off at a supplier keeps our own tyres lying «На ОТХ» (as a supplier
switched off does). Nothing here changes a price, a sale, an order or a closed period."""
from __future__ import annotations

import sqlite3
from collections import OrderedDict
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import store

# key → name, hint, on by default (what the panel sold before the page), which suppliers can send it (None: every supplier)
CATEGORIES = OrderedDict([
    ("passenger", {"name": "Легковые шины", "hint": "легковые и внедорожники", "default_on": True, "suppliers": None}),
    ("truck", {"name": "Шины «C» (лёгкогрузовые)", "hint": "коммерческие «C»; на Авито часть идёт в раздел «Шины для грузовиков»",
               "default_on": True, "suppliers": None}),
    ("wheels", {"name": "Диски", "hint": "отдельная выгрузка WebMIM", "default_on": True, "suppliers": (1,)}),
])
TYRES = ("passenger", "truck")
SUPCAT = "supcat"                 # the block of channels.offs that carries the supplier's switches («passenger|2»): never stored per channel
CAT_ON = "cat_on"                 # channel_off block: a category off by default switched on in this channel


def name(category: str) -> str:
    return CATEGORIES.get(category, {}).get("name", category)


def of_offer(offer) -> str:
    """The category of a tyre of the loads: «truck» for the commercial «C», else «passenger» (LT is never taken)."""
    return "truck" if (getattr(offer, "car_type", "") or "").strip().upper() == "C" else "passenger"


def sends(category: str, supplier_id: int) -> bool:
    """Whether this supplier can send this category at all (the discs: only the main WebMIM unload)."""
    only = CATEGORIES.get(category, {}).get("suppliers")
    return only is None or int(supplier_id) in only


# --- step 1: suppliers ------------------------------------------------------------------------------------------------------------------

def _rows(conn) -> Dict[Tuple[str, int], bool]:
    try:
        return {(c, int(s)): bool(on) for c, s, on in conn.execute("SELECT category, supplier_id, enabled FROM category_supplier")}
    except sqlite3.OperationalError:                   # a base before the table: every category as before
        return {}


def supplier_on(conn, category: str, supplier_id: int, rows=None) -> bool:
    if not sends(category, supplier_id):
        return False
    rows = _rows(conn) if rows is None else rows
    got = rows.get((category, int(supplier_id)))
    return CATEGORIES.get(category, {}).get("default_on", False) if got is None else got


def is_new(conn, category: str, supplier_id: int, rows=None) -> bool:
    """A category the owner never decided on and that is off by default: «новая»."""
    rows = _rows(conn) if rows is None else rows
    return (category, int(supplier_id)) not in rows and not CATEGORIES.get(category, {}).get("default_on", False)


def supplier_tokens(conn) -> Set[str]:
    """«passenger|2»: the tyre categories switched off at a supplier (the feeds, the site, the bot, the client's panel read them through
    channels.offs → channels.tokens)."""
    out = set()
    for (category, sid), on in _rows(conn).items():
        if category in TYRES and not on and sends(category, sid):
            out.add("%s|%d" % (category, sid))
    return out


# --- step 2: channels -------------------------------------------------------------------------------------------------------------------

def channel_has(channel: str, category: str) -> bool:
    """Whether the channel can carry the category at all. The discs (2026-12-24, the owner: «диски во всех каналах»): every Avito account
    (wheel_runtime), the site (its API /wheels), the client's panel (b2b_wheels) and every added channel with a file (channel_feed). The
    bot has no discs: its column / page shows none (it has no file; the pages know its kind)."""
    from . import channels
    if category == "wheels":
        if channels.account_of(channel) is not None or channel in (channels.SITE, channels.B2B):
            return True
        return channels.extra_of(channel) is not None      # the bot (an added channel of kind «bot»): hidden by the pages, no file
    return category in CATEGORIES


def default_in(channel: str, category: str) -> bool:
    """A category's switch in a channel nothing was saved for: as the panel sold before. The discs went only to the main Avito account:
    there they stay on by default; in every other channel they are new — off until the owner switches them on (block «cat_on»)."""
    from . import channels, connections
    if category == "wheels":
        return channels.account_of(channel) == connections.PRIMARY_ACCOUNT
    return CATEGORIES.get(category, {}).get("default_on", False)


def channel_cell(off: Dict[str, Set[str]], channel: str, category: str) -> Optional[bool]:
    """The channel's own switch of a category (None: the channel cannot carry it). `off`: channels.offs of the channel."""
    if not channel_has(channel, category):
        return None
    sections = set(off.get("sections", ()))
    if category in TYRES:
        return not ({"tires", category} & sections)
    if not default_in(channel, category):
        return category in set(off.get(CAT_ON, ()))
    return category not in sections


def wheels_on(conn, account_id: int) -> bool:
    """The discs go into this Avito account's feed: «Диски» on at WebMIM and in the channel (the main account: on by default, as before;
    every other account: off until switched on — «Категории товаров» or the channel's «Разделы поставщика», one flag)."""
    from . import channels
    if not supplier_on(conn, "wheels", 1):
        return False
    channel = channels.avito(account_id)
    try:
        rows = {(b, v) for b, v in conn.execute("SELECT block, value FROM channel_off WHERE channel = ? AND block IN ('sections', ?)",
                                                (channel, CAT_ON))}
    except sqlite3.OperationalError:
        return default_in(channel, "wheels")
    off = {"sections": {v for b, v in rows if b == "sections"}, CAT_ON: {v for b, v in rows if b == CAT_ON}}
    return bool(channel_cell(off, channel, "wheels"))


def applied(off: Dict[str, Set[str]], channel: str, wanted: Dict[str, bool]) -> Dict[str, Set[str]]:
    """The channel's blocks with the categories `wanted` ({category: on}); the other blocks and values stay. Both tyre categories off are
    kept as «tires» (the channel's switch «Шины», every tyre)."""
    new = {b: set(v) for b, v in off.items()}
    sections, cat_on = set(new.get("sections", ())), set(new.get(CAT_ON, ()))
    if any(c in wanted for c in TYRES):
        now = {c: wanted.get(c, channel_cell(off, channel, c)) for c in TYRES}
        sections -= {"tires", "passenger", "truck"}
        if not now["passenger"] and not now["truck"]:
            sections.add("tires")
        else:
            sections |= {c for c in TYRES if not now[c]}
    for category, on in wanted.items():
        if category in TYRES or channel_cell(off, channel, category) is None:
            continue
        if default_in(channel, category):
            (sections.discard if on else sections.add)(category)
        else:
            (cat_on.add if on else cat_on.discard)(category)
    new["sections"], new[CAT_ON] = sections, cat_on
    return new


# --- saving -------------------------------------------------------------------------------------------------------------------------

def save(conn, suppliers: Dict[Tuple[str, int], bool], channel_offs: Dict[str, Tuple[Dict[str, Set[str]], Dict[str, Set[str]]]],
         now: str, author: str, names: Optional[Dict] = None) -> List[str]:
    """Write the switches that changed: `suppliers` {(category, supplier id): on}, `channel_offs` {channel: (old blocks, new blocks)}.
    Every change goes into the journal («product_category»). Returns the changes in words."""
    names = names or {}
    rows = _rows(conn)
    said = []
    for (category, sid), on in sorted(suppliers.items()):
        was = supplier_on(conn, category, sid, rows)
        if not sends(category, sid) or was == bool(on):
            continue                                   # nothing changed: no row written (the default stays the default)
        conn.execute("INSERT INTO category_supplier (category, supplier_id, enabled, at, author) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(category, supplier_id) DO UPDATE SET enabled = excluded.enabled, at = excluded.at, author = excluded.author",
                     (category, int(sid), 1 if on else 0, now, author))
        who = names.get(("supplier", sid), "поставщик %d" % sid)
        store.write_audit(conn, now, author, "product_category", {"where": "supplier", "supplier": sid, "name": who, "category": category,
                                                                  "category_name": name(category), "on": bool(on)})
        said.append("%s · %s: %s" % (who, name(category), "берём" if on else "не берём"))
    for channel, (old, new) in sorted(channel_offs.items()):
        for block in ("sections", CAT_ON):
            was_v, now_v = set(old.get(block, ())), set(new.get(block, ()))
            for value in sorted(now_v - was_v):
                conn.execute("INSERT OR IGNORE INTO channel_off (channel, block, value) VALUES (?,?,?)", (channel, block, value))
            for value in sorted(was_v - now_v):
                conn.execute("DELETE FROM channel_off WHERE channel = ? AND block = ? AND value = ?", (channel, block, value))
        who = names.get(("channel", channel), channel)
        for category in CATEGORIES:
            before, after = channel_cell(old, channel, category), channel_cell(new, channel, category)
            if before is None or before == after:
                continue
            store.write_audit(conn, now, author, "product_category", {"where": "channel", "channel": channel, "name": who,
                                                                      "category": category, "category_name": name(category), "on": after})
            said.append("%s · %s: %s" % (who, name(category), "продаём" if after else "не продаём"))
    conn.commit()
    return said


def words(d: dict) -> str:
    """One line of the journal (panel/texts.py)."""
    where = "поставщик" if d.get("where") == "supplier" else "канал"
    verb = ("берём" if d.get("on") else "не берём") if d.get("where") == "supplier" else ("продаём" if d.get("on") else "не продаём")
    return "Категории товаров · %s «%s» · %s: %s" % (where, d.get("name", "?"), d.get("category_name") or d.get("category", "?"), verb)


def section_marks(off: Dict[str, Set[str]]) -> Iterable[str]:
    """The marks of channels.tokens for the categories: «sections|passenger», «supcat|truck|2»…"""
    for value in sorted(set(off.get("sections", ())) & {"passenger", "truck"}):
        yield "sections|" + value
    for value in sorted(off.get(SUPCAT, ())):
        yield "supcat|" + value
