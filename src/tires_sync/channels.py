"""«Настройки → Каналы продаж» (the owner 2026-12-07, plans/2026-12-07-channel-terms-plan.md): what goes and at what price, per channel.

A channel is an Avito account of the feed («avito:<id>») or the site («site»). The general «Бренды и наценки» and «Исключения» are the base;
a channel only overrides them, block by block:

* «Что выгружать» — blocks Бренды · Сезоны · Шипы · Радиусы · Тип авто · Поставщики. A block with nothing switched off is «Как общие» (it
  follows the general settings). «Своё» keeps the values this channel does not carry (channel_off): a channel may only narrow — what the
  general settings switch off stays off everywhere — and tyres lying «На ОТХ» stay, as with the general exclusion (filters.exclusion_reason).
  The brands of an Avito account are its tab «Бренды» of before (account_brands, PR #199), the site's choice of PR #198 (site_filters)
  is read as the site's blocks until the site's blocks are saved here.
* «Цены и наценки» — a correction in percentage points to the general percent of a brand (the owner's decision 1 of 2026-12-07):
  «ко всем брендам» (*, *, *), «весь бренд» (BRAND, *, *) and a cell (BRAND, season, small|large); the sum, never past ±10 points
  (decision 3), is added to the brand's percent. Rows are dated (channel_markup): «Действует с» a future day is applied by itself on that
  day, a planned row can be cancelled, every row is the history. The account's delta and its markups of brands (account.price_delta,
  the config «brand_delta») were moved here once, 1:1 (move_once): the feed's prices do not change.
* The price of the site (decision 2): «как общие наценки» (as before, the default), «как на Авито, аккаунт N» (with its corrections) or
  «своя наценка» (the site's own corrections, the same table).

Nothing here touches the Ids of the ads, the addresses, the phones, the terms of the supplier, the sales or the closed periods."""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import store

SITE = "site"
BLOCKS = ("brands", "seasons", "studs", "radii", "cars", "suppliers")
BLOCK_NAMES = {"brands": "Бренды", "seasons": "Сезоны", "studs": "Шипы", "radii": "Радиусы", "cars": "Тип авто", "suppliers": "Поставщики",
               "sections": "Разделы", "brands_on": "Бренды без условия", "seasons_on": "Сезоны, добавленные в канал",
               "cat_on": "Разделы, включённые в канал", "wheel_brands": "Диски: бренды", "wheel_radii": "Диски: диаметры"}
# 2026-12-08 (the owner: one section «Каналы продаж», «Бренды и условия» in every channel): two more blocks of channel_off, kept apart from
# BLOCKS (the blocks of «Что выгружать»): «sections» — a section of the supplier a channel does not carry («tires»); «brands_on» — the
# panel of the client only: a brand with no condition switched on (it goes at the supplier's price; none: hidden, as before).
# 2026-12-16 (the owner: «на сайт добавлял летние шины, а не выгружаются»): «seasons_on» — the seasons a channel carries by its own
# choice («Своё», ticked): every brand of the channel with a general % of that season goes, even when the general «Бренды и наценки» do
# not publish that season (summer on the site while Avito stays winter). Nothing saved here: the channel as before (it may only narrow).
# 2026-12-24 (the owner: «тумблеры разделов поставщика во всех каналах, с отбором брендов и размеров»): «cat_on» — a section off by default
# in this channel switched on (categories.CAT_ON, the same flag «Категории товаров» writes); «wheel_brands» / «wheel_radii» — the brands
# (brand keys) / the diameters of the discs this channel does not carry (wheel_channel.passes). Nothing saved: every disc of the section.
EXTRA_BLOCKS = ("sections", "brands_on", "seasons_on", "cat_on", "wheel_brands", "wheel_radii")
SECTIONS = {"tires": "Шины", "wheels": "Диски"}
B2B = "b2b"                                  # «Панель клиента (B2B)»: the catalog of the clients (panel/client_catalog.py)
B2B_BASE_KEY = "b2b_price_base"              # "general" (default: as before) | "avito:<id>": the conditions of an Avito account
SEASONS = {"winter": "Зима", "summer": "Лето", "all": "Всесезонные"}
STUDS = {"studded": "Шипованные", "plain": "Нешипованные"}
CARS = {"": "Легковые и внедорожники", "C": "Коммерческие «C»"}      # «LT» never goes (filters.exclusion_reason): not offered
SIZES = {"small": "до R17", "large": "от R18"}
ALL = ("*", "*", "*")
LIMIT = 10.0                       # the owner's decision 3 (2026-12-07): ±10 points over the general percent, as the account's delta was
MOVED_KEY = "channel_terms.moved"            # the account's delta, its markups of brands and its tab «Бренды» moved here (once)
SITE_MOVED_KEY = "channel_terms.site_moved"  # the site's blocks saved here: the choice of PR #198 is no longer read
SITE_PRICE_KEY = "site_price_mode"           # "general" (default) | "avito:<id>" | "own"
BIG_CUT = 0.2                      # «было → станет» asks for its own tick when a save takes off this share of a channel or more


def avito(account_id: int) -> str:
    return "avito:%d" % int(account_id)


def account_of(channel: str) -> Optional[int]:
    if channel.startswith("avito:") and channel[6:].isdigit():
        return int(channel[6:])
    return None


def moscow_day() -> str:
    """The owner's day (Moscow, UTC+3) now: the day the dated corrections are read for."""
    return (datetime.utcnow() + timedelta(hours=3)).date().isoformat()


def clean_brand(text: str) -> str:
    from .connections import _clean_brand
    return _clean_brand(text)


# --- «Что выгружать» ----------------------------------------------------------------------------------------------------------------

def offs(conn, channel: str) -> Dict[str, Set[str]]:
    """{block: the values this channel does not carry}; an empty set: «Как общие»."""
    out: Dict[str, Set[str]] = {b: set() for b in BLOCKS + EXTRA_BLOCKS}
    for block, value in conn.execute("SELECT block, value FROM channel_off WHERE channel = ?", (channel,)):
        out.setdefault(block, set()).add(value)
    from . import categories                     # «Категории товаров» (2026-12-17): the tyre categories switched off at a supplier, for
    out[categories.SUPCAT] = categories.supplier_tokens(conn)     # every channel alike (never stored per channel; empty: as before)
    return out


def set_offs(conn, channel: str, new: Dict[str, Iterable[str]], now: str, author: str) -> List[str]:
    """Keep the switched-off values of the blocks given (a block not given keeps its values). The brands of an Avito account are written
    with their journal of before (account_brands); every other block: one line «channel_export». Returns the changes in words."""
    from . import account_brands
    old = offs(conn, channel)
    said = []
    for block in BLOCKS + EXTRA_BLOCKS:
        if block not in new:
            continue
        want = {str(v) for v in new[block]}
        gone, came = sorted(want - old.get(block, set())), sorted(old.get(block, set()) - want)
        if not gone and not came:
            continue
        if block == "brands" and account_of(channel) is not None:
            account_brands.set_off(conn, account_of(channel), want, now, author)
        else:
            for value in gone:
                conn.execute("INSERT OR IGNORE INTO channel_off (channel, block, value) VALUES (?,?,?)", (channel, block, value))
            for value in came:
                conn.execute("DELETE FROM channel_off WHERE channel = ? AND block = ? AND value = ?", (channel, block, value))
            store.write_audit(conn, now, author, "channel_export", {"channel": channel, "block": block, "off": gone, "on": came})
        said.append(export_words(block, gone, came))
    if channel == SITE:
        store.set_state(conn, SITE_MOVED_KEY, "1")
        conn.commit()
    return said


def export_words(block: str, off_list, on_list) -> str:
    """One change of «Что выгружать» in words (the flash and «История»); «seasons_on» stores the seasons added, so its words turn."""
    from . import categories

    def names(values):
        return ", ".join((SEASONS.get(v, v) if block in ("seasons", "seasons_on") else
                          (SECTIONS.get(v) or categories.name(v)) if block in ("sections", "cat_on") else v) for v in list(values)[:15])
    if block == "cat_on":
        return "разделы: %s%s" % (("включить " + names(off_list)) if off_list else "",
                                  ((" · " if off_list else "") + "выключить " + names(on_list)) if on_list else "")
    if block == "seasons_on":
        return "сезоны: %s%s" % (("добавить в канал " + names(off_list)) if off_list else "",
                                 ((" · " if off_list else "") + "не добавлять " + names(on_list)) if on_list else "")
    return "%s: %s%s" % (BLOCK_NAMES.get(block, block).lower(), ("не выгружать " + names(off_list)) if off_list else "",
                         ((" · " if off_list else "") + "вернуть " + names(on_list)) if on_list else "")


def tokens(off: Dict[str, Set[str]]) -> frozenset:
    """The blocks other than the brands as the feed's filter reads them (Settings.channel_off): «seasons|winter», «radii|15»…"""
    marks = {"%s|%s" % (block, value) for block in BLOCKS if block != "brands" for value in off.get(block, ())}
    if "tires" in off.get("sections", ()):                 # «Разделы → Шины» off: no tyre at all, «На ОТХ» too (filters.exclusion_reason)
        marks.add("sections|tires")
    from . import categories                               # «Категории товаров» (2026-12-17): a tyre category off here or at a supplier
    marks.update(categories.section_marks(off))
    return frozenset(marks)


def section_blocked(offer, marks, on_oth: bool = False) -> bool:
    """A tyre of a category this channel does not carry («Категории товаров», 2026-12-17): every tyre («sections|tires»), its category
    («sections|passenger» / «sections|truck») — «На ОТХ» too; its category switched off at its supplier («supcat|passenger|2») — but our
    own tyres lying «На ОТХ» stay (as a supplier switched off)."""
    if not marks:
        return False
    if "sections|tires" in marks:
        return True
    from .categories import of_offer
    category = of_offer(offer)
    if "sections|" + category in marks:
        return True
    if on_oth:
        return False
    from .suppliers import supplier_of_id
    return "supcat|%s|%d" % (category, supplier_of_id(offer.goods_id)) in marks


def blocked(offer, marks: frozenset) -> bool:
    """Whether a block of the channel keeps this position off (not the brands: they join excluded_brands)."""
    if not marks:
        return False
    if section_blocked(offer, marks):
        return True
    from .suppliers import supplier_of_id
    season = offer.season.value
    if "seasons|" + season in marks:
        return True
    if season == "winter" and "studs|" + ("studded" if offer.studded else "plain") in marks:
        return True
    if "radii|%d" % int(offer.diameter) in marks:
        return True
    if "cars|" + (getattr(offer, "car_type", "") or "").strip().upper() in marks:
        return True
    return "suppliers|%d" % supplier_of_id(offer.goods_id) in marks


def added_pairs(settings, off: Dict[str, Set[str]]) -> Set[tuple]:
    """(brand, Season) the channel adds by its «seasons_on»: a brand the general «Бренды» publish (some season on, not excluded), not
    switched off in the channel, with a general % of that season, the season not switched off in the channel and not published yet."""
    from .models import Season
    seasons = set(off.get("seasons_on", ())) - set(off.get("seasons", ())) - {"unknown"}
    if not seasons:
        return set()
    brands = ({b for b, _s in settings.enabled} - set(settings.excluded_brands)) - set(off.get("brands", ()))
    out = set()
    for brand in brands:
        for season in seasons:
            try:
                pair = (brand, Season(season))
            except ValueError:
                continue
            if pair in settings.pricing and pair not in settings.enabled:
                out.add(pair)
    return out


def narrowed(settings, off: Dict[str, Set[str]]):
    """The settings with this channel's «Что выгружать»: its brands join the excluded ones, its other blocks go to channel_off, its
    «seasons_on» switch on the seasons of its brands the general settings price but do not publish (added_pairs). Nothing chosen: the
    very same object (the feed as before)."""
    changes = {}
    plus = added_pairs(settings, off)
    if plus:
        changes["enabled"] = frozenset(set(settings.enabled) | plus)
    brands = set(off.get("brands", ()))
    if brands - set(settings.excluded_brands):
        changes["excluded_brands"] = frozenset(set(settings.excluded_brands) | brands)
    marks = tokens(off)
    if marks:
        changes["channel_off"] = frozenset(set(getattr(settings, "channel_off", frozenset())) | marks)
    return dataclasses.replace(settings, **changes) if changes else settings


def summary(off: Dict[str, Set[str]]) -> Dict[str, str]:
    """{block: «как общие» | «− 2»} for the list of channels."""
    out = {b: ("как общие" if not off.get(b) else "− %d" % len(off[b])) for b in BLOCKS}
    plus = sorted(set(off.get("seasons_on", ())) - set(off.get("seasons", ())), key=list(SEASONS).index)
    if plus:
        out["seasons"] = "своё: " + ", ".join(SEASONS.get(v, v) for v in plus)
    return out


# --- «Цены и наценки» ---------------------------------------------------------------------------------------------------------------

def _num(value) -> float:
    return round(float(value), 4)


def _rows(conn, channel: str) -> List[dict]:
    rows = conn.execute("SELECT id, brand, season, size, delta, valid_from, at, author, cancelled_at, cancelled_by FROM channel_markup "
                        "WHERE channel = ? ORDER BY valid_from, id", (channel,)).fetchall()
    return [dict(zip(("id", "brand", "season", "size", "delta", "valid_from", "at", "author", "cancelled_at", "cancelled_by"), r))
            for r in rows]


def marks_on(conn, channel: str, day: Optional[str] = None) -> Dict[Tuple[str, str, str], float]:
    """{(brand, season, size): points} in force on `day` (Moscow; today by default), the zero ones left out (they are «как общие»)."""
    day = day or moscow_day()
    found: Dict[Tuple[str, str, str], float] = {}
    for r in _rows(conn, channel):
        if r["cancelled_at"] or r["valid_from"] > day:
            continue
        found[(r["brand"], r["season"], r["size"])] = float(r["delta"])
    return {k: v for k, v in found.items() if v}


def delta_of(marks: Dict[Tuple[str, str, str], float], brand_key: str, season: str, size: str) -> float:
    """The points of a brand's percent on this channel: «ко всем брендам» + «весь бренд» + the cell, never past ±10."""
    if not marks:
        return 0.0
    brand = clean_brand(brand_key)
    value = marks.get(ALL, 0.0) + marks.get((brand, "*", "*"), 0.0)
    cell = marks.get((brand, season, size))
    if cell:
        value += cell
    return round(max(-LIMIT, min(LIMIT, value)), 4)


def priced(settings, marks: Dict[Tuple[str, str, str], float]):
    """The settings with this channel's corrections on the percents of every brand × season; none: the very same object."""
    if not marks:
        return settings
    pricing = {}
    for key, rule in settings.pricing.items():
        season = getattr(key[1], "value", str(key[1]))
        small, large = delta_of(marks, key[0], season, "small"), delta_of(marks, key[0], season, "large")
        pricing[key] = dataclasses.replace(rule, pct_small=rule.pct_small + small, pct_large=rule.pct_large + large)
    return dataclasses.replace(settings, pricing=pricing)


def check_value(value: float) -> float:
    import math
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not -LIMIT <= value <= LIMIT:
        raise ValueError("Поправка: число от −10 до +10 процентных пунктов.")
    return _num(value)


def set_marks(conn, channel: str, wanted: Dict[Tuple[str, str, str], float], valid_from: str, today: str, now: str, author: str,
              mirror: bool = True) -> int:
    """Write the corrections that differ from the ones in force on their day. `valid_from` empty or not after today: at once (today);
    a later day: planned, applied by itself that day. Returns the number of rows written. An Avito account's «ко всем брендам» and
    «весь бренд» are copied to its old fields too (account.price_delta, «brand_delta»), so a rollback of the code keeps its prices."""
    day = valid_from if valid_from and valid_from > today else today
    base = marks_on(conn, channel, day)
    written = 0
    for key, value in sorted(wanted.items()):
        value = check_value(value)
        if value == _num(base.get(key, 0.0)):
            continue
        conn.execute("INSERT INTO channel_markup (channel, brand, season, size, delta, valid_from, at, author) VALUES (?,?,?,?,?,?,?,?)",
                     (channel, key[0], key[1], key[2], value, day, now, author))
        store.write_audit(conn, now, author, "channel_markup", {"channel": channel, "brand": key[0], "season": key[1], "size": key[2],
                                                                "was": _num(base.get(key, 0.0)), "delta": value, "from": day,
                                                                "planned": day > today})
        written += 1
    if written and mirror and day <= today and account_of(channel) is not None:
        _mirror(conn, account_of(channel), today)
    return written


def _mirror(conn, account_id: int, today: str) -> None:
    from . import connections
    marks = marks_on(conn, avito(account_id), today)
    conn.execute("UPDATE account SET price_delta = ? WHERE id = ?", (float(marks.get(ALL, 0.0)), account_id))
    config = connections.get_config(conn, "avito", account_id)
    brands = {b: v for (b, s, z), v in marks.items() if b != "*" and s == "*" and z == "*"}
    if brands:
        config["brand_delta"] = brands
    else:
        config.pop("brand_delta", None)
    if conn.execute("SELECT 1 FROM connection WHERE kind = 'avito' AND owner_id = ?", (account_id,)).fetchone():
        conn.execute("UPDATE connection SET config = ? WHERE kind = 'avito' AND owner_id = ?", (json.dumps(config, ensure_ascii=False), account_id))
    elif brands:
        connections.set_config(conn, "avito", account_id, config, datetime.utcnow().isoformat(timespec="seconds"), "server")
    conn.commit()


def planned(conn, channel: str, today: str) -> List[dict]:
    return [r for r in _rows(conn, channel) if not r["cancelled_at"] and r["valid_from"] > today]


def cancel(conn, row_id: int, today: str, now: str, author: str) -> dict:
    row = conn.execute("SELECT channel, brand, season, size, delta, valid_from, cancelled_at FROM channel_markup WHERE id = ?",
                       (row_id,)).fetchone()
    if row is None:
        raise ValueError("Запись не найдена.")
    if row[6] or row[5] <= today:
        raise ValueError("Отменить можно только запланированное изменение, которое ещё не применилось.")
    conn.execute("UPDATE channel_markup SET cancelled_at = ?, cancelled_by = ? WHERE id = ?", (now, author, row_id))
    store.write_audit(conn, now, author, "channel_markup_cancel", {"channel": row[0], "brand": row[1], "season": row[2], "size": row[3],
                                                                   "delta": row[4], "from": row[5]})
    return {"channel": row[0], "brand": row[1], "season": row[2], "size": row[3], "delta": row[4], "valid_from": row[5]}


def key_label(brand: str, season: str, size: str) -> str:
    if (brand, season, size) == ALL:
        return "Ко всем брендам"
    if season == "*" and size == "*":
        return "%s · весь бренд" % brand
    return "%s · %s %s" % (brand, SEASONS.get(season, season), SIZES.get(size, size))


def history(conn, channel: str, today: str, limit: int = 300) -> List[dict]:
    """The rows of the corrections, newest first: «было → стало», the day it acts from, planned / cancelled / in force."""
    last: Dict[Tuple[str, str, str], float] = {}
    out = []
    for r in _rows(conn, channel):
        key = (r["brand"], r["season"], r["size"])
        was = last.get(key, 0.0)
        status = "cancelled" if r["cancelled_at"] else ("planned" if r["valid_from"] > today else "done")
        if not r["cancelled_at"]:
            last[key] = float(r["delta"])
        out.append(dict(r, was=was, label=key_label(*key), status=status, moved=(r["valid_from"] == "")))
    out.sort(key=lambda r: (r["at"] or "", r["id"]), reverse=True)
    return out[:limit]


# --- the site ------------------------------------------------------------------------------------------------------------------------

def site_price_mode(conn) -> str:
    mode = store.get_state(conn, SITE_PRICE_KEY) or "general"
    if mode in ("general", "own"):
        return mode
    account = account_of(mode)
    if account is not None and conn.execute("SELECT 1 FROM account WHERE id = ?", (account,)).fetchone():
        return mode
    return "general"


def set_site_price_mode(conn, mode: str, now: str, author: str) -> None:
    if mode not in ("general", "own") and account_of(mode) is None:
        raise ValueError("Неизвестный вариант цены сайта.")
    was = site_price_mode(conn)
    store.set_state(conn, SITE_PRICE_KEY, mode)
    store.write_audit(conn, now, author, "site_price_mode", {"was": was, "mode": mode, "was_name": base_label(conn, was),
                                                             "mode_name": base_label(conn, mode)})


def site_offs(conn, offers: Optional[Iterable] = None) -> Dict[str, Set[str]]:
    """The site's blocks. Until they are saved here, a choice «Свои настройки» of PR #198 (site_filters) is read as blocks: what it did
    not tick among the values of the loads is off."""
    off = offs(conn, SITE)
    if store.get_state(conn, SITE_MOVED_KEY) or any(off.get(b) for b in BLOCKS) or offers is None:
        return off
    from . import site_filters
    legacy = site_filters.legacy_offs(conn, offers)
    return dict(off, **legacy) if legacy else off


def site_settings(conn, settings, offers: Optional[Iterable] = None, day: Optional[str] = None, off=None, mode: Optional[str] = None,
                  marks=None, own=None):
    """The settings the catalog of the site is built with: its «Что выгружать», its price (general / as an Avito account / own) and its
    own brands (2026-12-08; `own`: other rows, for «было → станет»)."""
    s = narrowed(settings, site_offs(conn, offers) if off is None else off)
    mode = site_price_mode(conn) if mode is None else mode
    if marks is None:
        if mode == "own":
            marks = marks_on(conn, SITE, day)
        elif account_of(mode) is not None:
            marks = marks_on(conn, mode, day)
        else:
            marks = {}
    return with_own(priced(s, marks), own_on(conn, SITE) if own is None else own, general=settings)


# --- the move of before (once) -------------------------------------------------------------------------------------------------------

def move_once(conn, now: str) -> int:
    """Move the account's delta (account.price_delta), its markups of brands (config «brand_delta») and its tab «Бренды»
    (account_brand_off) here, 1:1, once: rows «с самого начала» (valid_from ''), author «перенос». The old fields stay as they are."""
    if store.get_state(conn, MOVED_KEY):
        return 0
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (MOVED_KEY,)).fetchone():     # another process was first
            conn.commit()
            return 0
        moved = 0
        columns = {row[1] for row in conn.execute("PRAGMA table_info(account)")}
        accounts = conn.execute("SELECT id, %s FROM account" % ("price_delta" if "price_delta" in columns else "0")).fetchall()
        for account_id, delta in accounts:
            channel = avito(account_id)
            if delta:
                conn.execute("INSERT INTO channel_markup (channel, brand, season, size, delta, valid_from, at, author) VALUES (?,?,?,?,?,?,?,?)",
                             (channel, "*", "*", "*", float(delta), "", now, "перенос"))
                moved += 1
            row = conn.execute("SELECT config FROM connection WHERE kind = 'avito' AND owner_id = ?", (account_id,)).fetchone()
            config = json.loads(row[0]) if row and row[0] else {}
            for brand, value in sorted((config.get("brand_delta") or {}).items()):
                if float(value) and clean_brand(brand) == brand:         # the old code found only a clean key (set_brand_deltas)
                    conn.execute("INSERT INTO channel_markup (channel, brand, season, size, delta, valid_from, at, author) "
                                 "VALUES (?,?,?,?,?,?,?,?)", (channel, clean_brand(brand), "*", "*", float(value), "", now, "перенос"))
                    moved += 1
        if conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'account_brand_off'").fetchone():
            for account_id, key in conn.execute("SELECT account_id, brand_key FROM account_brand_off").fetchall():
                conn.execute("INSERT OR IGNORE INTO channel_off (channel, block, value) VALUES (?,?,?)", (avito(account_id), "brands", key))
                moved += 1
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (MOVED_KEY, now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return moved


# --- more channels: another site, own channels (the owner 2026-12-08) ------------------------------------------------------------------
# A channel added on «Каналы продаж» («+ Добавить канал»): «ch:<id>», a row of sales_channel — kind «site» (another site) or «custom»
# (Дром, Маркет, a B2B price list…). It has «Что выгружать» and «Цены и наценки» as the others and a link to a file of its positions
# (channel_feed.py). Switched off: the link gives nothing. Removed only while nothing of it was ever saved; otherwise only switched off.
# An Avito account is added the way «Подключения» add it (connections.create_account): its keys are entered there.

KINDS = {"site": "Сайт", "custom": "Свой канал"}
BOT = "bot"                        # the channel «Бот» (bot.py): made by «Подключения → Боты», never by «+ Добавить канал»; no file
KIND_NAMES = dict(KINDS, bot="Бот")
SITE_NAME_KEY = "channel_name.site"
NAME_MAX = 60


def extra_key(channel_id: int) -> str:
    return "ch:%d" % int(channel_id)


def extra_of(channel: str) -> Optional[int]:
    if channel.startswith("ch:") and channel[3:].isdigit():
        return int(channel[3:])
    return None


def _extra(row) -> dict:
    return dict(zip(("id", "kind", "name", "enabled", "token", "created_at", "author"), row))


def list_extra(conn) -> List[dict]:
    return [_extra(r) for r in conn.execute("SELECT id, kind, name, enabled, token, created_at, author FROM sales_channel ORDER BY id")]


def get_extra(conn, channel_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, kind, name, enabled, token, created_at, author FROM sales_channel WHERE id = ?", (channel_id,)).fetchone()
    return _extra(row) if row else None


def by_token(conn, token: str) -> Optional[dict]:
    row = conn.execute("SELECT id, kind, name, enabled, token, created_at, author FROM sales_channel WHERE token = ?", (token,)).fetchone()
    return _extra(row) if row else None


def _clean_name(name: str) -> str:
    name = " ".join(str(name or "").split())
    if not 1 <= len(name) <= NAME_MAX:
        raise ValueError("Название канала: от 1 до %d символов." % NAME_MAX)
    return name


def add_extra(conn, kind: str, name: str, now: str, author: str) -> int:
    import secrets
    if kind not in KINDS:
        raise ValueError("Неизвестный тип канала.")
    name = _clean_name(name)
    cur = conn.execute("INSERT INTO sales_channel (kind, name, enabled, token, created_at, author) VALUES (?,?,1,?,?,?)",
                       (kind, name, secrets.token_hex(16), now, author))
    store.write_audit(conn, now, author, "sales_channel", {"channel": extra_key(cur.lastrowid), "action": "add", "kind": kind, "name": name})
    return cur.lastrowid


def bot_row(conn) -> Optional[dict]:
    """The channel «Бот» (the first one of kind bot), None while the bot never asked for it."""
    row = conn.execute("SELECT id, kind, name, enabled, token, created_at, author FROM sales_channel WHERE kind = ? ORDER BY id LIMIT 1",
                       (BOT,)).fetchone()
    return _extra(row) if row else None


def ensure_bot(conn, now: str, author: str) -> dict:
    """The channel «Бот» of «Каналы продаж», made once (its «Что выгружать», prices and own brands are read when the bot offers «свои»)."""
    import secrets
    found = bot_row(conn)
    if found is not None:
        return found
    cur = conn.execute("INSERT INTO sales_channel (kind, name, enabled, token, created_at, author) VALUES (?,?,1,?,?,?)",
                       (BOT, "Бот", secrets.token_hex(16), now, author))
    store.write_audit(conn, now, author, "sales_channel", {"channel": extra_key(cur.lastrowid), "action": "add", "kind": BOT, "name": "Бот"})
    return get_extra(conn, cur.lastrowid)


BASE_WORDS = {"general": "как общие", "own": "своя наценка"}


def base_label(conn, mode: str) -> str:
    """The words of a base of the prices for the journal: «как общие», «своя наценка» or the name of the Avito account (the review of #223:
    never «general → avito:2»)."""
    if mode in BASE_WORDS:
        return BASE_WORDS[mode]
    if account_of(mode or "") is not None:
        try:
            return name_of(conn, mode)
        except Exception:                                    # noqa: BLE001 — a journal line never fails a save
            return "аккаунт Авито №%d" % account_of(mode)
    return str(mode or "—")


def name_of(conn, channel: str) -> str:
    if channel == SITE:
        return store.get_state(conn, SITE_NAME_KEY) or "Сайт"
    if channel == B2B:
        return "Панель клиента (B2B)"
    found = extra_of(channel)
    if found is not None:
        row = get_extra(conn, found)
        return row["name"] if row else channel
    from . import connections
    return connections.display_name(conn, account_of(channel))


def rename(conn, channel: str, name: str, now: str, author: str) -> None:
    """The site and an added channel; an Avito account is named by its cabinet (connections.display_name)."""
    name = _clean_name(name)
    was = name_of(conn, channel)
    if channel == SITE:
        store.set_state(conn, SITE_NAME_KEY, name)
    elif extra_of(channel) is not None:
        conn.execute("UPDATE sales_channel SET name = ? WHERE id = ?", (name, extra_of(channel)))
    else:
        raise ValueError("Имя аккаунта Авито берётся из его кабинета.")
    store.write_audit(conn, now, author, "sales_channel", {"channel": channel, "action": "rename", "was": was, "name": name})


def set_extra_enabled(conn, channel_id: int, on: bool, now: str, author: str) -> None:
    conn.execute("UPDATE sales_channel SET enabled = ? WHERE id = ?", (1 if on else 0, channel_id))
    store.write_audit(conn, now, author, "sales_channel", {"channel": extra_key(channel_id), "action": "on" if on else "off"})


def b2b_base(conn) -> str:
    """The base of the prices of «Панель клиента»: "general" (the general «Бренды и наценки», no correction of an account: as before) or
    "avito:<id>" (the conditions of that Avito account, its corrections included)."""
    mode = store.get_state(conn, B2B_BASE_KEY) or "general"
    account = account_of(mode)
    if account is not None and conn.execute("SELECT 1 FROM account WHERE id = ?", (account,)).fetchone():
        return mode
    return "general"


def set_b2b_base(conn, mode: str, now: str, author: str) -> None:
    if mode != "general" and account_of(mode) is None:
        raise ValueError("Неизвестная основа цены панели клиента.")
    was = b2b_base(conn)
    store.set_state(conn, B2B_BASE_KEY, mode)
    store.write_audit(conn, now, author, "b2b_price_base", {"channel": B2B, "was": was, "mode": mode, "was_name": base_label(conn, was),
                                                            "mode_name": base_label(conn, mode)})


@dataclasses.dataclass(frozen=True)
class B2BTerms:
    """What «Панель клиента (B2B)» of «Каналы продаж» changes in the catalog of the clients: nothing set — nothing changes."""
    off: frozenset = frozenset()             # brand keys not shown to any client
    plus: frozenset = frozenset()            # brand keys with no condition shown at the supplier's price (0 %)
    marks: tuple = ()                        # the corrections in points: the base's (an Avito account) and the panel's own, added
    tires_off: bool = False
    hidden: frozenset = frozenset()          # «Категории товаров» (2026-12-17): the marks of the categories not shown (channels.section_blocked)

    def hides(self, offer) -> bool:
        return bool(self.hidden) and section_blocked(offer, self.hidden)

    def delta(self, brand_key: str, season: str, size: str) -> float:
        value = sum(delta_of(m, brand_key, season, size) for m in self.marks)   # the base's and the panel's: ±10 in all, as the page says
        return round(max(-LIMIT, min(LIMIT, value)), 4)


def b2b_terms(conn, day: Optional[str] = None, off=None, marks=None, base: Optional[str] = None) -> B2BTerms:
    """The settings of the channel «Панель клиента» (the arguments: other values, for «было → станет»)."""
    off = offs(conn, B2B) if off is None else off
    base = b2b_base(conn) if base is None else base
    parts = []
    if account_of(base) is not None:
        parts.append(marks_on(conn, base, day))
    parts.append(marks_on(conn, B2B, day) if marks is None else marks)
    return B2BTerms(off=frozenset(off.get("brands", ())), plus=frozenset(off.get("brands_on", ())),
                    marks=tuple(m for m in parts if m), tires_off="tires" in off.get("sections", ()),
                    hidden=frozenset(m for m in tokens(off) if m.startswith(("sections|", "supcat|"))))


def b2b_level_pct(pct: float, level: Optional[float] = None) -> float:
    """The % of a client's tyre after the discount of its level (Старт / Партнёр / Ключевой / Флагман of «B2B → Программы»; the owner
    2026-12-08, «вариант Б»: the price × (1 − level %)): (1 + pct)(1 − level) − 1. `level` None or 0 — no level (the program is off or the
    client does not «Продаёт»): the very same %, the price does not change. The program prices by it (b2b_program.level_price)."""
    if not level:
        return pct
    return round(((1 + float(pct) / 100) * (1 - float(level) / 100) - 1) * 100, 6)


def is_empty(conn, channel: str) -> bool:
    """Nothing of the channel was ever saved: no «Что выгружать», no correction (planned or cancelled too), no own brand."""
    return not any(conn.execute("SELECT 1 FROM %s WHERE channel = ? LIMIT 1" % table, (channel,)).fetchone()
                   for table in ("channel_off", "channel_markup", "channel_brand", "channel_brand_pending"))


def delete_extra(conn, channel_id: int, now: str, author: str) -> None:
    channel = extra_key(channel_id)
    if not is_empty(conn, channel):
        raise ValueError("У канала есть сохранённые настройки и история: его можно только выключить.")
    row = get_extra(conn, channel_id)
    conn.execute("DELETE FROM sales_channel WHERE id = ?", (channel_id,))
    store.write_audit(conn, now, author, "sales_channel", {"channel": channel, "action": "delete", "name": row["name"] if row else ""})


# --- own brands of a channel (the owner 2026-12-08) ------------------------------------------------------------------------------------
# A brand the general «Бренды и наценки» do not carry, added to one channel only: its own percent over the purchase per season and size
# (as the general percent of a brand), on or off. The general settings never see it; the general exclusion of a brand stays above it,
# and a brand × season the general settings carry is theirs (the row then waits). The corrections «Цены и наценки» do not apply to it.

PCT_MIN, PCT_MAX = -50.0, 300.0


def check_pct(value) -> float:
    import math
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not PCT_MIN <= value <= PCT_MAX:
        raise ValueError("Наценка бренда: число от −50 до +300 %.")
    return _num(value)


def own_rows(conn, channel: str) -> Dict[Tuple[str, str], Tuple[float, float, bool]]:
    """{(brand, season): (pct_small, pct_large, on)} of the channel."""
    return {(b, s): (float(a), float(z), bool(on)) for b, s, a, z, on in conn.execute(
        "SELECT brand_key, season, pct_small, pct_large, enabled FROM channel_brand WHERE channel = ?", (channel,))}


def own_on(conn, channel: str) -> Dict[Tuple[str, str], Tuple[float, float]]:
    return {k: (a, z) for k, (a, z, on) in own_rows(conn, channel).items() if on}


def own_waits(general, brand: str, season: str) -> str:
    """Why an own row does not act now: «» — it acts."""
    from .models import Season
    if brand in set(general.excluded_brands):
        return "бренд выключен в общих настройках"
    if (brand, Season(season)) in general.enabled:
        return "этот сезон бренда теперь есть в общих «Бренды и наценки» — действует общая наценка"
    return ""


def with_own(settings, own: Dict[Tuple[str, str], Tuple[float, float]], general=None):
    """The settings with the channel's own brands: their seasons switched on and priced by their own percent. None: the very same object.
    `general`: the general settings the conflicts are read from (the general exclusion and a brand × season of the general win)."""
    if not own:
        return settings
    from .models import PricingRule, Season
    general = settings if general is None else general
    enabled, pricing = set(settings.enabled), dict(settings.pricing)
    for (brand, season), (small, large) in sorted(own.items()):
        if own_waits(general, brand, season):
            continue
        enabled.add((brand, Season(season)))
        pricing[(brand, Season(season))] = PricingRule(pct_small=float(small), pct_large=float(large))
    if enabled == set(settings.enabled) and pricing == settings.pricing:
        return settings
    return dataclasses.replace(settings, enabled=frozenset(enabled), pricing=pricing)


def set_own(conn, channel: str, wanted: Dict[Tuple[str, str], Tuple[float, float, bool]], now: str, author: str) -> int:
    """Keep exactly the rows `wanted` of the channel's own brands; every change into the journal. Returns the number of changes."""
    old = own_rows(conn, channel)
    changed = 0
    for key in sorted(set(old) | set(wanted)):
        was, will = old.get(key), wanted.get(key)
        if was == will:
            continue
        if will is None:
            conn.execute("DELETE FROM channel_brand WHERE channel = ? AND brand_key = ? AND season = ?", (channel,) + key)
        else:
            small, large = check_pct(will[0]), check_pct(will[1])
            conn.execute("INSERT INTO channel_brand (channel, brand_key, season, pct_small, pct_large, enabled, at, author) VALUES (?,?,?,?,?,?,?,?) "
                         "ON CONFLICT(channel, brand_key, season) DO UPDATE SET pct_small = excluded.pct_small, pct_large = excluded.pct_large, "
                         "enabled = excluded.enabled, at = excluded.at, author = excluded.author",
                         (channel, key[0], key[1], small, large, 1 if will[2] else 0, now, author))
        store.write_audit(conn, now, author, "channel_brand", {
            "channel": channel, "brand": key[0], "season": key[1],
            "was": list(was) if was else None, "now": list(will) if will else None})
        changed += 1
    return changed


def pending(conn, channel: str) -> Set[str]:
    """The brands of the channel's «Свои бренды» waiting for a percent («нужна наценка»): they go nowhere (2026-12-24)."""
    return {r[0] for r in conn.execute("SELECT brand_key FROM channel_brand_pending WHERE channel = ?", (channel,))}


def set_pending(conn, channel: str, wanted: Iterable[str], now: str, author: str) -> int:
    """Keep exactly `wanted` as the brands waiting for a percent; every change into the journal. Returns the number of changes."""
    old, will = pending(conn, channel), set(wanted)
    for brand in sorted(old - will):
        conn.execute("DELETE FROM channel_brand_pending WHERE channel = ? AND brand_key = ?", (channel, brand))
        store.write_audit(conn, now, author, "channel_brand", {"channel": channel, "brand": brand, "pending": False})
    for brand in sorted(will - old):
        conn.execute("INSERT OR IGNORE INTO channel_brand_pending (channel, brand_key, at, author) VALUES (?,?,?,?)", (channel, brand, now, author))
        store.write_audit(conn, now, author, "channel_brand", {"channel": channel, "brand": brand, "pending": True})
    return len(old ^ will)


def brand_candidates(conn, settings, offers: Optional[Iterable] = None) -> Dict[str, int]:
    """{brand key: positions in the loads now}: every brand of the loads and of the brands ever seen (seen_brand), but the ones the general
    «Бренды» publish and the ones the general settings exclude."""
    found: Dict[str, int] = {}
    for o in offers or ():
        found[o.brand_key] = found.get(o.brand_key, 0) + 1
    for (key,) in conn.execute("SELECT brand_key FROM seen_brand WHERE brand_key != ''"):
        found.setdefault(key, 0)
    published = {b for b, _s in settings.enabled}
    return {k: v for k, v in found.items() if k not in published and k not in set(settings.excluded_brands) and k.strip()}


def extra_settings(conn, channel: str, settings, day: Optional[str] = None, off=None, marks=None, own=None):
    """The settings an added channel («ch:<id>») is built with: its «Что выгружать», its corrections, its own brands."""
    s = narrowed(settings, offs(conn, channel) if off is None else off)
    s = priced(s, marks_on(conn, channel, day) if marks is None else marks)
    return with_own(s, own_on(conn, channel) if own is None else own, general=settings)
