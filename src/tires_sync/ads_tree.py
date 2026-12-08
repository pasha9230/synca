"""«Аналитика рекламы» как в Roistat (the owner 2026-11-12: «не вижу сортировки, возьми пример с Roistat», «хочу видеть в разрезе: аккаунт →
объявления, по каждому объявлению, бренду, ширине, профилю, диаметру, модели бренда»). Read only: the rows of ads_spend.report (the spending
of the period per ad and its sales from the orders) put into a tree of groups.

- The levels: LEVELS, any of them in any order (the address `g`, kept for the person in user_pref LEVELS_PREF); «ad» is the leaf. An ad gets
  its brand, model, width, profile and diameter from the position of the catalog behind our Id of the ad (`avito_ad.ad_id`): the Id an
  account adopted for a code (mirror_feed.adopted_maps), the Id of a retired ad, the alias of a code of an account with the alias scheme,
  else the supplier's code in the Id (`<code>`, `<code>_aN`, `<code>-x4`, `<code>_r<stamp>`). No our Id, or no such position: «Без данных».
  The positions are read in one query for the page (both periods together).
- The totals of a group are the sums of its ads; the formulas (metrics) are taken from the sums, a dash (None) for a division by zero.
- The sort: any numeric column, inside every group (the groups by their own totals), the empty values below in both directions.
- The previous period of the same length: the change, %, of the spending, the pieces and the ДРР of «Итого» and of the groups of the top level."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import ads_spend, user_prefs

LEVELS = {"account": "Аккаунт", "brand": "Бренд", "model": "Модель", "width": "Ширина", "profile": "Профиль", "diameter": "Диаметр",
          "ad": "Объявление"}
DEFAULT_LEVELS = ("account", "brand", "ad")
NO_DATA = "Без данных"
LEVELS_PREF = "ads.levels"
COLUMNS_PREF = "ads.cols2"           # 2026-12-07: the new default of 7 columns for everybody (the old choice under «ads.cols» is left)
SHOWN_DEFAULT = ("spend", "views", "contacts", "cpl", "pieces", "cpa", "profit")
SUMS = ("spend", "views", "contacts", "pieces", "orders", "revenue", "margin", "no_purchase", "promo")
# (key, the header, how it is counted): the order of the funnel (the owner 2026-11-12)
COLUMNS = (
    ("spend", "Расход", "Всё, что Авито взяло за объявления за период: размещение и продвижение."),
    ("views", "Просмотры", "Просмотры объявлений за период по статистике Авито."),
    ("cpm", "Цена 1000 просмотров", "Цена тысячи просмотров: расходы ÷ просмотры × 1000. Прочерк — просмотров нет."),
    ("contacts", "Контакты", "Контакты за период по статистике Авито: показ телефона и сообщения."),
    ("contact_conv", "Конверсия в контакт", "Контакты ÷ просмотры × 100 %. Прочерк — просмотров нет."),
    ("cpl", "Цена контакта", "Цена контакта: расходы ÷ контакты. Прочерк — контактов нет."),
    ("pieces", "Продано шин", "Шины, проданные по объявлению: заказы на этапе «Выполнено» или «Отправлен в ТК», "
                               "пришедшие через чат объявления, и записанные по ним продажи."),
    ("sale_conv", "Конверсия в продажу", "Заказы с продажей ÷ контакты × 100 %. Считаются заказы, а не штуки. Прочерк — контактов нет."),
    ("cpa", "Реклама на шину", "Сколько рекламы ушло на одну проданную шину: расходы ÷ проданные штуки. Прочерк — продаж нет."),
    ("revenue", "Выручка", "Сумма продаж объявления за период."),
    ("margin", "Маржа", "Как в «Продажах»: выручка минус закупка с условиями поставщика, комиссия и продвижение позиции."),
    ("profit", "Прибыль после рекламы", "Маржа − расходы на рекламу. Минус — реклама не окупилась."),
    ("drr", "ДРР", "Доля рекламных расходов: расходы ÷ выручка × 100 %. Прочерк — выручки нет."),
    ("romi", "Окупаемость (ROMI)", "Окупаемость рекламы: (маржа − расходы на рекламу) ÷ расходы на рекламу × 100 %. Прочерк — расходов нет."),
    ("bid", "Цена просмотра на Авито", "Текущая цена просмотра объявления в кабинете Авито и дневной лимит. Только в строке объявления."),
)
SORTABLE = tuple(c[0] for c in COLUMNS if c[0] != "bid")
HIDDEN_DEFAULT: Tuple[str, ...] = tuple(c[0] for c in COLUMNS if c[0] not in SHOWN_DEFAULT)
DELTAS = ("spend", "pieces", "drr")
KPI_DELTAS = ("spend", "pieces", "cpa", "drr", "profit", "contacts", "cpl")      # the cards on top (2026-12-07): the change of «Итого»
GOOD_UP = ("pieces", "profit", "contacts")                                        # a growth is good; for the rest (the money spent) bad
TOP_BRANDS = 8
EATERS = 10


# ---- the levels and the columns of the person --------------------------------------------------------------------------------------

def parse_levels(text: str) -> Optional[Tuple[str, ...]]:
    """The levels of the address («account,brand,ad»): known ones, each once, in their order; None when none is left."""
    out: List[str] = []
    for part in str(text or "").split(","):
        part = part.strip()
        if part in LEVELS and part not in out:
            out.append(part)
    return tuple(out) or None


def saved_levels(conn, login: str) -> Tuple[str, ...]:
    saved = user_prefs.get(conn, login, LEVELS_PREF) if login else None
    return (parse_levels(",".join(map(str, saved))) if isinstance(saved, list) else None) or DEFAULT_LEVELS


def save_levels(conn, login: str, levels: Iterable[str], now: str) -> None:
    levels = list(levels)
    if login and levels != list(saved_levels(conn, login)):
        user_prefs.put(conn, login, LEVELS_PREF, levels, now)


def hidden_columns(conn, login: str) -> List[str]:
    saved = user_prefs.get(conn, login, COLUMNS_PREF) if login else None
    if not isinstance(saved, list):
        return list(HIDDEN_DEFAULT)
    return [c[0] for c in COLUMNS if c[0] in saved]


def save_columns(conn, login: str, shown: Iterable[str], now: str) -> List[str]:
    """«Колонки»: every column not in `shown` is hidden, kept for the login."""
    shown = set(shown)
    hidden = [c[0] for c in COLUMNS if c[0] not in shown]
    user_prefs.put(conn, login, COLUMNS_PREF, hidden, now)
    return hidden


# ---- the formulas --------------------------------------------------------------------------------------------------------------------

def _div(a: float, b: float, times: float = 1.0, digits: int = 2) -> Optional[float]:
    return round(a / b * times, digits) if b else None


def metrics(sums: dict) -> dict:
    """The sums of a row (an ad or a group) and the formulas of the funnel; None (a dash) for a division by zero."""
    m = {k: sums.get(k, 0) for k in SUMS}
    for k in ("spend", "revenue", "margin", "promo"):
        m[k] = round(float(m[k]), 2)
    spend = m["spend"]
    m.update(cpm=_div(spend, m["views"], 1000), contact_conv=_div(m["contacts"], m["views"], 100, 1), cpl=_div(spend, m["contacts"]),
             sale_conv=_div(m["orders"], m["contacts"], 100, 1), cpa=_div(spend, m["pieces"]), profit=round(m["margin"] - spend, 2),
             drr=ads_spend.drr(spend, m["revenue"]), romi=_div(m["margin"] - spend, spend, 100, 1))
    return m


def change(current, previous) -> Optional[float]:
    """The change against the previous period, %; None when there is nothing to compare with."""
    if current is None or previous is None or not previous:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


# ---- our Id → the position of the catalog --------------------------------------------------------------------------------------------

def _id_codes(conn, account_id: int, today: date) -> Dict[str, str]:
    """{Id: code} the account knows without the code in the Id: adopted Ids, retired ads, aliases. Per account, not per ad."""
    from . import mirror_feed
    out: Dict[str, str] = {}
    for ad_id, code in conn.execute("SELECT ad_id, goods_id FROM retired_ad WHERE account_id = ? AND ad_id <> ''", (account_id,)):
        out.setdefault(str(ad_id), str(code))
    if mirror_feed.alias_scheme(conn, account_id):
        for (code,) in conn.execute("SELECT goods_id FROM published_state WHERE account_id = ?", (account_id,)):
            out.setdefault(mirror_feed.alias_id(account_id, code), code)
    for code, bound in mirror_feed.adopted_maps(conn, account_id, today)[0].items():
        out[str(bound)] = str(code)
    return out


def attributes(conn, ads: Iterable[Tuple[int, str]], today: date) -> Dict[Tuple[int, str], Optional[dict]]:
    """{(account, our Id): {brand, model, width, profile, diameter} or None} of the ads: the positions are read in one query."""
    from . import mirror_feed
    ads = {(a, str(i)) for a, i in ads if i}
    known = {a: _id_codes(conn, a, today) for a in {a for a, _ in ads}}
    code_of = {(a, i): known[a].get(i) or mirror_feed.supplier_code(i) for a, i in ads}
    found: Dict[str, dict] = {}
    names = brand_names(conn)
    for goods_id, text in conn.execute("SELECT goods_id, data FROM catalog_item WHERE goods_id IN (SELECT value FROM json_each(?))",
                                       (json.dumps(sorted(set(code_of.values()))),)):
        try:
            data = json.loads(text)
        except ValueError:
            continue
        brand = str(data.get("brand_raw") or "").strip()
        key = brand_key(data.get("brand_key") or brand) if brand else ""
        found[goods_id] = {"brand": brand_label(key, brand, names) if brand else "", "brand_key": key, "model": str(data.get("model_raw") or "").strip(),
                           "width": int(data.get("width") or 0), "profile": int(data.get("height") or 0), "diameter": int(data.get("diameter") or 0)}
    return {k: found.get(code) for k, code in code_of.items()}


def brand_key(raw: str) -> str:
    """One key of a brand however the suppliers spell it (2026-12-07: Гиславед / Gislaved, КОРДИАНТ / Cordiant): the key of the catalog
    (webmim.brand_key: the Russian names of MIM to the Latin key) without the mark of the supplier («S2:»)."""
    from . import webmim
    text = re.sub(r"^S\d+:", "", str(raw or "").strip())
    return webmim.brand_key(text)


def brand_names(conn) -> Dict[str, str]:
    """{key: the name of the brand on Avito} of the brand map (brand_map, «Сопоставления»): the name a group of a brand shows."""
    from . import store
    out: Dict[str, str] = {}
    for key, name in store.load_brand_map(conn).items():
        if name:
            out.setdefault(brand_key(key), name)
    return out


def brand_label(key: str, raw: str, names: Dict[str, str]) -> str:
    """The name of the brand: as on Avito (brand_map); else the supplier's spelling when it is Latin and not all capitals; else the key
    in the usual case («GISLAVED» → «Gislaved»)."""
    if key in names:
        return names[key]
    if raw and not re.search("[А-Яа-яЁё]", raw) and not raw.isupper():
        return raw
    return key.title() if key.isupper() else key


def _group(level: str, leaf: dict) -> Tuple[object, str]:
    """(the key, the label) of the group of `level` the ad belongs to; the key None is «Без данных»."""
    if level == "account":
        return leaf["account_id"], leaf["account"]
    attrs = leaf["attrs"]
    if level == "brand":
        return (attrs["brand_key"], attrs["brand"]) if attrs and attrs["brand"] else (None, NO_DATA)
    if level == "model":
        if not attrs or not attrs["model"]:
            return None, NO_DATA
        label = ("%s %s" % (attrs["brand"], attrs["model"])).strip()
        return "%s %s" % (attrs.get("brand_key", ""), attrs["model"].casefold()), label
    value = attrs.get(level) if attrs else 0
    if not value:
        return None, NO_DATA
    return value, ("R%d" % value if level == "diameter" else str(value))


# ---- the tree --------------------------------------------------------------------------------------------------------------------------

def _leaves(accounts: List[dict], only: str) -> List[dict]:
    out = []
    for acc in accounts:
        for r in acc["every"]:
            if (only == "sales" and not r["pieces"]) or (only == "spend" and not r["spend"]):
                continue
            out.append({"account_id": acc["id"], "account": acc["name"], "row": r, "attrs": None,
                        "m": metrics(dict(r, orders=r.get("orders", 0)))})
    return out


def _sort_key(sort: str, desc: bool):
    def key(node):
        value = node["m"].get(sort)
        empty = value is None
        return (empty, 0 if empty else (-value if desc else value), -node["m"]["spend"], node["tie"])
    return key


def _sums(leaves: List[dict]) -> dict:
    return {k: sum(leaf["m"][k] for leaf in leaves) for k in SUMS}


def _tree(leaves: List[dict], levels: Tuple[str, ...], sort: str, desc: bool, parent: str, depth: int, out: List[dict]) -> None:
    key = _sort_key(sort, desc)
    if not levels:
        return
    level, rest = levels[0], levels[1:]
    if level == "ad":
        nodes = [{"m": leaf["m"], "tie": (leaf["account_id"], leaf["row"]["avito_id"]), "leaf": leaf} for leaf in leaves]
        nodes.sort(key=key)
        for n in nodes[:ads_spend.ROWS_MAX]:
            r = n["leaf"]["row"]
            out.append({"kind": "ad", "id": "%s/%d.%d" % (parent, n["leaf"]["account_id"], r["avito_id"]), "parent": parent, "depth": depth,
                        "label": r["title"] or "№%s" % r["avito_id"], "level": level, "m": n["m"], "ad": r, "count": 1, "delta": None,
                        "account": n["leaf"]["account"], "account_id": n["leaf"]["account_id"]})
        if len(nodes) > ads_spend.ROWS_MAX:
            out.append({"kind": "more", "id": parent + "/more", "parent": parent, "depth": depth, "label": "", "level": level,
                        "m": {}, "count": len(nodes) - ads_spend.ROWS_MAX, "delta": None, "shown": ads_spend.ROWS_MAX, "of": len(nodes)})
        return
    buckets: Dict[object, dict] = {}
    for leaf in leaves:
        k, label = _group(level, leaf)
        buckets.setdefault(k, {"key": k, "label": label, "leaves": []})["leaves"].append(leaf)
    nodes = []
    for b in buckets.values():
        b["m"] = metrics(_sums(b["leaves"]))
        b["tie"] = (b["key"] is None, b["label"])
        nodes.append(b)
    nodes.sort(key=key)
    for n in nodes:
        node_id = "%s/%s:%s" % (parent, level, "-" if n["key"] is None else n["key"])
        out.append({"kind": "group", "id": node_id, "parent": parent, "depth": depth, "label": n["label"], "level": level, "key": n["key"],
                    "m": n["m"], "count": len(n["leaves"]), "delta": None, "leaf_level": not rest})
        _tree(n["leaves"], rest, sort, desc, node_id, depth + 1, out)


def _filled(leaves: List[dict]) -> set:
    """The columns some ad has a value in: a dash is none, nor a zero of a sum."""
    out = {c for c in SORTABLE if any(leaf["m"][c] is not None and (leaf["m"][c] != 0 or c in ("drr", "romi", "cpm")) for leaf in leaves)}
    if any(leaf["row"]["bid"] for leaf in leaves):                       # as before: the column comes with the first price read
        out.add("bid")
    return out


def _matches(leaf: dict, words: List[str]) -> bool:
    """The search of the page: every word in the name of the ad, our Id, the number on Avito, the brand or the model."""
    r, a = leaf["row"], leaf["attrs"] or {}
    text = " ".join(str(x) for x in (r["title"], r["ad_id"], r["avito_id"], a.get("brand", ""), a.get("model", ""), leaf["account"])).casefold()
    return all(w in text for w in words)


def _series(conn, leaves: List[dict], since: str, until: str, per_day: dict) -> List[dict]:
    """The days of the period: the spending of the ads shown and the tyres they sold (the chart «Расход и продажи»). The same rows as the
    table: the sum of the days is «Итого»."""
    keys = {(leaf["account_id"], leaf["row"]["avito_id"]) for leaf in leaves}
    days: Dict[str, dict] = {}
    start, end = date.fromisoformat(since), date.fromisoformat(until)
    for n in range((end - start).days + 1):
        day = (start + timedelta(days=n)).isoformat()
        days[day] = {"day": day, "spend": 0.0, "pieces": 0}
    for account_id, avito_id, day, rub in conn.execute(
            "SELECT account_id, avito_id, day, SUM(spend) FROM ad_spend_day WHERE avito_id <> ? AND day >= ? AND day <= ? "
            "GROUP BY account_id, avito_id, day", (ads_spend.MARK, since, until)):
        if (account_id, avito_id) in keys and day in days:
            days[day]["spend"] += rub or 0.0
    for key, sold in per_day.items():
        if key in keys:
            for day, pieces in sold.items():
                if day in days:
                    days[day]["pieces"] += pieces
    for d in days.values():
        d["spend"] = round(d["spend"], 2)
    return list(days.values())


def _brands(leaves: List[dict]) -> List[dict]:
    """«Куда уходит реклама и что приносит»: the brands by the spending, the first TOP_BRANDS and the rest in one line."""
    buckets: Dict[object, dict] = {}
    for leaf in leaves:
        key, label = _group("brand", leaf)
        buckets.setdefault(key, {"name": label, "leaves": []})["leaves"].append(leaf)
    lines = sorted(({"name": b["name"], "key": k, "m": metrics(_sums(b["leaves"]))} for k, b in buckets.items()),
                   key=lambda x: (-x["m"]["spend"], x["key"] is None, x["name"]))
    lines = [x for x in lines if x["m"]["spend"] or x["m"]["pieces"]]
    if len(lines) > TOP_BRANDS:
        rest = lines[TOP_BRANDS:]
        sums = {k: sum(x["m"][k] for x in rest) for k in SUMS}
        lines = lines[:TOP_BRANDS] + [{"name": "Остальные (%d)" % len(rest), "key": "", "m": metrics(sums)}]
    return lines


def _eaters(leaves: List[dict]) -> List[dict]:
    """The ads that took money and sold nothing in the period, the most spending first (the list of what to do)."""
    out = [leaf for leaf in leaves if leaf["m"]["spend"] > 0 and not leaf["m"]["pieces"] and leaf["row"]["avito_id"]]
    out.sort(key=lambda leaf: (-leaf["m"]["spend"], leaf["account_id"], leaf["row"]["avito_id"]))
    return [{"label": leaf["row"]["title"] or "№%s" % leaf["row"]["avito_id"], "ad": leaf["row"], "m": leaf["m"],
             "account": leaf["account"], "account_id": leaf["account_id"]} for leaf in out[:EATERS]]


def build(conn, today: date, days: int, levels: Iterable[str], sort: str = "spend", desc: bool = True, only: str = "", *, custom: bool = False,
          reference_today: Optional[date] = None, query: str = "", account: Optional[int] = None, brand: str = "") -> dict:
    """The page: the tree of the period, «Итого» and the change against the previous period of the same length. Read only.
    2026-12-07: the search `query`, the account and the brand (its key) narrow the ads (both periods); the days for the chart, the brands,
    the ads without sales; the choices of the filters."""
    if days not in ads_spend.PERIODS and not (custom and 1 <= days <= ads_spend.KEEP_DAYS):
        raise ValueError("invalid period")
    levels = parse_levels(",".join(levels)) or DEFAULT_LEVELS
    sort = sort if sort in SORTABLE else "spend"
    only = only if only in ads_spend.FILTERS else ""
    per_day: dict = {}
    now = ads_spend.report(conn, today, days, custom=custom, reference_today=reference_today, per_day=per_day)
    before = ads_spend.report(conn, today - timedelta(days=days), days, custom=custom, reference_today=reference_today)
    leaves, old = _leaves(now["accounts"], only), _leaves(before["accounts"], only)
    attrs = attributes(conn, [(leaf["account_id"], leaf["row"]["ad_id"]) for leaf in leaves + old], reference_today or today)
    for leaf in leaves + old:
        leaf["attrs"] = attrs.get((leaf["account_id"], str(leaf["row"]["ad_id"]))) if leaf["row"]["ad_id"] else None
    brand_options: Dict[str, str] = {}
    for leaf in leaves:
        key, label = _group("brand", leaf)
        if key is not None:
            brand_options.setdefault(key, label)
    accounts = [{"id": a["id"], "name": a["name"]} for a in now["accounts"]]
    account = account if account in {a["id"] for a in accounts} else None
    brand = brand if brand in brand_options or brand == "-" else ""
    words = [w for w in str(query or "").casefold().split() if w][:5]

    def keep(leaf):
        return ((account is None or leaf["account_id"] == account)
                and (not brand or (_group("brand", leaf)[0] or "-") == brand)
                and (not words or _matches(leaf, words)))
    if account is not None or brand or words:
        leaves, old = [x for x in leaves if keep(x)], [x for x in old if keep(x)]
    rows: List[dict] = []
    _tree(leaves, levels, sort, desc, "", 0, rows)
    total = {"m": metrics(_sums(leaves)), "count": len(leaves)}
    prev_total = metrics(_sums(old))
    total["delta"] = {k: change(total["m"][k], prev_total[k]) for k in DELTAS}
    total["prev"] = prev_total
    total["kpi"] = {k: change(total["m"][k], prev_total[k]) for k in KPI_DELTAS}
    if levels[0] != "ad":
        prev_top: Dict[object, List[dict]] = {}
        for leaf in old:
            prev_top.setdefault(_group(levels[0], leaf)[0], []).append(leaf)
        for row in rows:
            if row["depth"] == 0 and row["kind"] == "group":
                was = metrics(_sums(prev_top.get(row["key"], [])))
                row["delta"] = {k: change(row["m"][k], was[k]) for k in DELTAS}
    return {"days": days, "since": now["since"], "until": now["until"], "prev_since": before["since"], "prev_until": before["until"],
            "levels": levels, "sort": sort, "desc": desc, "only": only, "rows": rows, "total": total, "filled": _filled(leaves),
            "accounts": now["accounts"], "none": now["none"], "query": " ".join(words), "account": account, "brand": brand,
            "account_options": accounts, "brand_options": sorted(brand_options.items(), key=lambda kv: kv[1].casefold()),
            "series": _series(conn, leaves, now["since"], now["until"], per_day), "brands": _brands(leaves), "eaters": _eaters(leaves),
            "comparison_incomplete": any(a["covered"] < days for a in now["accounts"] + before["accounts"])}
