"""«Каналы продаж → канал → Свои бренды» (the owner 2026-12-24, for every channel): many brands at once, without numbers.

The tab has three blocks: «Уже в этом канале» (the own brands, their percent per season, on/off, «убрать»), «Есть в других каналах» (the own
brands of the other channels, one click or the whole block — their percent is copied and shown in «было → станет» before saving) and
«Остальные бренды каталога поставщиков» (with the count of positions). A brand may be added without a percent: there is no percent of the
channel that would apply to it (an own brand is priced only by its own percent; the corrections «Цены и наценки» never touch it), so it is
kept as «нужна наценка» (channels.pending) and goes nowhere until a percent of some season is set — as an empty season goes nowhere now.
«Задать наценку выбранным» puts the same numbers on the ticked brands. The names are matched loosely (case, spaces, hyphens, dots, ё,
the Cyrillic typed for the Latin, a typo) — on the server for the typed names, in channel_brands.js while typing."""
from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .. import account_brands, channels, connections

_CYR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "ts",
                 "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def norm(text: str) -> str:
    """«Kumho», «KUMHO », «кумхо», «Kum-ho» → «kumho»: lower case, the Cyrillic spelt in Latin, only letters and digits."""
    out = "".join(_CYR.get(ch, ch) for ch in (text or "").lower())
    return re.sub(r"[^0-9a-z]+", "", out)


def _name_of(key: str) -> str:
    """The brand itself of a key: «S2:KUMHO» → «KUMHO»."""
    found = re.match(r"S\d+:(.*)$", key)
    return found.group(1) if found else key


def resolve(typed: str, names: Dict[str, str]) -> List[str]:
    """The keys of `names` ({key: label}) the typed name means exactly (loosely spelt): «kumho» → every supplier's KUMHO."""
    want = norm(typed)
    if not want:
        return []
    return [k for k, label in names.items() if want in (norm(label), norm(_name_of(k)), norm(k))]


def similar(typed: str, names: Dict[str, str], limit: int = 5) -> List[str]:
    """The labels nearest to a typed name nothing matched exactly: a typo, a part of the name."""
    want = norm(typed)
    if not want:
        return []
    scored = []
    for k, label in names.items():
        n = norm(_name_of(k))
        score = difflib.SequenceMatcher(None, want, n).ratio()
        if n.startswith(want) or want in n:
            score += 0.5
        if score >= 0.6:
            scored.append((-score, label))
    return [label for _s, label in sorted(scored)[:limit]]


def split_names(raw: str) -> List[str]:
    """Several names typed in one field: by commas, semicolons, new lines."""
    return [" ".join(p.split()) for p in re.split(r"[,;\n\r]+", raw or "") if p.strip()]


# --- the form ------------------------------------------------------------------------------------------------------------------------

def _pct(raw, what: str) -> Optional[float]:
    raw = (raw or "").strip().replace(",", ".").replace("−", "-").replace(" ", "").rstrip("%")
    if not raw:
        return None
    try:
        return channels.check_pct(float(raw))
    except ValueError:
        raise ValueError("%s: наценка — число от −50 до +300 %%." % what)


def season_pcts(form, prefix: str, label: str) -> Dict[str, Tuple[float, float]]:
    """{season: (small, large)} of the fields «<prefix>|<season>|small/large»; a season with both empty is not carried."""
    out = {}
    for season, name in channels.SEASONS.items():
        small = _pct(form.get("%s|%s|small" % (prefix, season)), "%s · %s до R17" % (label, name))
        large = _pct(form.get("%s|%s|large" % (prefix, season)), "%s · %s от R18" % (label, name))
        if small is None and large is None:
            continue
        if small is None or large is None:
            raise ValueError("%s · %s: укажите наценку и до R17, и от R18." % (label, name))
        out[season] = (small, large)
    return out


def other_channels(conn, channel: str, all_channels: Iterable[str]) -> List[str]:
    """The channels whose own brands may be copied here: every other channel but the panel of the client (it has no own brands)."""
    return [c for c in all_channels if c != channel and c != channels.B2B]


def parse(conn, channel: str, settings, offers, form, all_channels: Iterable[str]):
    """(own rows wanted, brands waiting for a percent, labels added): the tab's form read. Raises ValueError with words for the owner."""
    suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
    stored, waiting = channels.own_rows(conn, channel), channels.pending(conn, channel)
    mine = {b for b, _s in stored} | waiting
    found = channels.brand_candidates(conn, settings, offers)
    addable = {k: account_brands.label(k, suppliers) for k in found if k not in mine}
    own: Dict[Tuple[str, str], Tuple[float, float, bool]] = {}
    pending: Set[str] = set()
    # «Уже в этом канале»: as the form left them; every season cleared — the brand waits for a percent (no longer refused)
    with_rows = {b for b, _s in stored}
    table = mine | {b for b in form.getlist("row") if b in addable}          # a brand added in the open «было → станет» is a row too
    for brand in sorted(table):
        if form.get("del|" + brand) == "1":
            continue
        label = account_brands.label(brand, suppliers)
        on = form.get("on|" + brand) == "1" if brand in with_rows else True   # a brand getting its first percent goes out
        pcts = season_pcts(form, "o|" + brand, label)
        if not pcts:
            pending.add(brand)
        for season, (small, large) in pcts.items():
            own[(brand, season)] = (small, large, on)
    # the additions: ticked in «Остальные», copied from another channel (one, ticked, the whole block), typed by hand
    added: Dict[str, Optional[Dict[str, Tuple[float, float]]]] = {}       # brand → the percent copied (None: none)
    copy = list(form.getlist("copy"))
    if form.get("copy_one"):
        copy.append(form.get("copy_one"))
    others = set(other_channels(conn, channel, all_channels))
    if form.get("copy_all") in others:
        src = form.get("copy_all")
        copy += ["%s|%s" % (src, b) for b in {b for b, _s in channels.own_rows(conn, src)} | channels.pending(conn, src)]
    for item in copy:
        src, _sep, brand = item.partition("|")
        if src not in others or brand not in addable or brand in added or brand in table:
            continue
        rows = {s: (a, z) for (b, s), (a, z, _on) in channels.own_rows(conn, src).items() if b == brand}
        added[brand] = rows or None
    for brand in form.getlist("add"):
        if brand in addable and brand not in added and brand not in table:
            added[brand] = None
    missing = []
    for typed in split_names(form.get("new_brand", "")):
        keys = resolve(typed, addable)
        if keys:
            for k in keys:
                if k not in table and k not in added:     # a brand of another channel: its percent, as ticking it in that block
                    src = next((c for c in sorted(others) if any(b == k for b, _s in channels.own_rows(conn, c))), None)
                    added[k] = {s: (a, z) for (b, s), (a, z, _on) in channels.own_rows(conn, src).items() if b == k} if src else None
            continue
        if resolve(typed, {b: account_brands.label(b, suppliers) for b in table}):
            continue                                                          # already here: nothing to add, no refusal
        if resolve(typed, {b: b for b in account_brands.general_brands(settings)}):
            raise ValueError("Бренд «%s» уже есть в «Общих настройках»: его условие в канале задаётся во вкладке «Бренды и условия»." % typed)
        near = similar(typed, addable)
        missing.append("«%s»%s" % (typed, (" — похожие: " + ", ".join(near)) if near else ""))
    if missing:
        raise ValueError("Не найдено в каталоге поставщиков (или бренд выключен в общих настройках): %s. Отметьте нужный в списке ниже."
                         % "; ".join(missing))
    # «Задать наценку выбранным»: the same numbers on the ticked brands (and on the ones being added, with its tick)
    mass = season_pcts(form, "mass", "Задать выбранным")
    if mass:
        picked = set(form.getlist("pick"))
        targets = {b for b in picked if b in table and form.get("del|" + b) != "1"}
        if form.get("mass_new") == "1":                 # «и добавляемым»: the ticked ones and the rows «новый, не сохранён» (2026-12-25)
            targets |= set(added) | {b for b in table if b not in mine and form.get("del|" + b) != "1"}
        if not targets:
            raise ValueError("«Задать наценку выбранным»: отметьте бренды в таблице (или добавляемые бренды с галочкой «и добавляемым»).")
        for brand in sorted(targets):
            if brand in added:
                added[brand] = dict(added[brand] or {}, **mass)
                continue
            on = any(v[2] for (b, _s), v in own.items() if b == brand) or brand in pending
            for season, (small, large) in mass.items():
                own[(brand, season)] = (small, large, on)
            pending.discard(brand)
    for brand, rows in added.items():
        if rows:
            for season, (small, large) in rows.items():
                own[(brand, season)] = (small, large, True)
        else:
            pending.add(brand)
    pending -= {b for b, _s in own}
    return own, pending, sorted(account_brands.label(b, suppliers) for b in added)


def raw_rows(conn, channel: str, form) -> Dict[Tuple[str, str], Tuple[str, str, bool]]:
    """The rows of «Уже в этом канале» as typed (strings), to show the form again after a refusal without losing the edits."""
    out = {}
    mine = {b for b, _s in channels.own_rows(conn, channel)} | channels.pending(conn, channel) | set(form.getlist("row"))
    for brand in sorted(mine):
        if form.get("del|" + brand) == "1":
            continue
        on = form.get("on|" + brand) == "1"
        for season in channels.SEASONS:
            small = form.get("o|%s|%s|small" % (brand, season), "")
            large = form.get("o|%s|%s|large" % (brand, season), "")
            if small or large:
                out[(brand, season)] = (small, large, on)
    return out


# --- the view ------------------------------------------------------------------------------------------------------------------------

def _pct_words(rows: Dict[str, Tuple[float, float]]) -> str:
    return " · ".join("%s %g / %g %%" % (channels.SEASONS[s], a, z) for s, (a, z) in sorted(rows.items(), key=lambda kv: list(channels.SEASONS).index(kv[0])))


def view(conn, channel: str, settings, offers, all_channels: Iterable[str], name_of, own=None, pending=None) -> dict:
    """What the tab shows. `own` / `pending`: the form's (while «было → станет» is open or after a refusal), None — as saved."""
    suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
    stored, waiting = channels.own_rows(conn, channel), channels.pending(conn, channel)
    own = stored if own is None else own
    pending = waiting if pending is None else pending
    positions = Counter(o.brand_key for o in offers or ())
    found = channels.brand_candidates(conn, settings, offers)
    shown = {b for b, _s in own} | set(pending)
    saved = {b for b, _s in stored} | waiting
    rows = []
    for brand in sorted(shown | saved, key=lambda k: account_brands.label(k, suppliers).lower()):
        removed = brand not in shown
        source = stored if removed else own
        seasons = {s: source.get((brand, s)) for s in channels.SEASONS}
        need = not any(seasons.values())
        waits = sorted({channels.own_waits(settings, brand, s) for s, v in seasons.items() if v} - {""})
        rows.append({"brand": brand, "label": account_brands.label(brand, suppliers), "positions": positions.get(brand, 0),
                     "seasons": seasons, "on": need or any(v and v[2] for v in seasons.values()), "need": need, "waits": waits,
                     "removed": removed, "new": brand not in saved, "has_rows": any(b == brand for b, _s in stored)})
    taken = shown | saved
    others, in_others = [], set()
    for src in other_channels(conn, channel, all_channels):
        src_rows = channels.own_rows(conn, src)
        brands = {b for b, _s in src_rows} | channels.pending(conn, src)
        items = []
        for brand in sorted(brands - taken, key=lambda k: account_brands.label(k, suppliers).lower()):
            if brand not in found:                    # now in the general settings or excluded there: nothing to add
                continue
            pcts = {s: (a, z) for (b, s), (a, z, _on) in src_rows.items() if b == brand}
            items.append({"brand": brand, "label": account_brands.label(brand, suppliers), "positions": found.get(brand, 0),
                          "pct": _pct_words(pcts), "value": "%s|%s" % (src, brand)})
            in_others.add(brand)
        if items:
            others.append({"channel": src, "name": name_of(src), "brands": items})
    rest = sorted(({"brand": k, "label": account_brands.label(k, suppliers), "count": n}
                   for k, n in found.items() if k not in taken and k not in in_others), key=lambda c: c["label"].lower())
    return {"rows": rows, "others": others, "rest": rest, "need": sum(1 for r in rows if r["need"] and not r["removed"]),
            "general": len(account_brands.general_brands(settings)), "addable": len(rest) + len(in_others)}
