"""«История цены» of one position (the owner 2026-12-10): what changed its price and when, in one list.

Sources, each only as far back as it is kept (nothing is made up; before its start a source says «нет данных до …»):
- the supplier's purchase: supplier_price_change (catalog_archive.record_prices, Moscow time);
- the own price of each account: own_price_hist, read from the copies of the settings (own_price_log, UTC);
- the brand's percent: brand_pricing_log («Бренды и наценки» with dates, #164, UTC).
Our price at each moment is counted as the feed counts it: the settings in force then (the settings version), the purchase known then and
today's corrections of the account or channel (their own history is not read here: said on the page)."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from . import channels, connections, own_price_log
from .config import settings_from_dict
from .pricing import position_price

SHOWN = 200        # events shown, the newest first
FIELD = {True: "pct_small", False: "pct_large"}


def msk(at_utc: str) -> str:
    """A UTC stamp of the panel as a Moscow one (the supplier's history is kept in Moscow time)."""
    try:
        return (datetime.fromisoformat(str(at_utc)[:19]) + timedelta(hours=3)).isoformat(timespec="seconds")
    except ValueError:
        return str(at_utc or "")


def _utc(at_msk: str) -> str:
    try:
        return (datetime.fromisoformat(str(at_msk)[:19]) - timedelta(hours=3)).isoformat(timespec="seconds")
    except ValueError:
        return str(at_msk or "")


def _rub(value) -> str:
    return "%s ₽" % "{:,}".format(int(round(float(value)))).replace(",", " ")


def _pct(value) -> str:
    return "—" if value is None else ("%+g %%" % float(value)).replace(".", ",").replace("-", "−")


class _Purchase:
    """The supplier's purchase at a Moscow moment: from its changes; before the history starts it is unknown."""

    def __init__(self, conn, goods_id: str, current: float):
        self.changes = [(at, was, price) for at, was, price in conn.execute(
            "SELECT at, was, price FROM supplier_price_change WHERE goods_id = ? ORDER BY id", (goods_id,))]
        row = conn.execute("SELECT since, price FROM supplier_price_last WHERE goods_id = ?", (goods_id,)).fetchone()
        self.since = (row[0] if row else "") or ""
        self.last = float(row[1]) if row else float(current or 0)

    def at(self, when: str) -> Optional[float]:
        if not self.since or when < self.since:
            return None
        known = None
        for at, was, price in self.changes:
            if at <= when:
                known = price
            elif known is None:
                return was
            else:
                break
        return known if known is not None else self.last


class _Settings:
    """The settings version in force at a UTC moment, read once each."""

    def __init__(self, conn):
        self.conn = conn
        self.versions = [(r[0], r[1]) for r in conn.execute("SELECT id, created FROM settings_version ORDER BY id")]
        self.cache: Dict[int, object] = {}
        self._created = [created for _, created in self.versions]

    def at(self, when_utc: str):
        import bisect
        n = bisect.bisect_right(self._created, when_utc)
        if n == 0:
            return None
        vid = self.versions[n - 1][0]
        if vid not in self.cache:
            import json
            raw = json.loads(self.conn.execute("SELECT json FROM settings_version WHERE id = ?", (vid,)).fetchone()[0])
            raw["version"] = vid
            self.cache[vid] = settings_from_dict(raw, enforce_pct_limit=False)
        return self.cache[vid]


def channels_of(conn) -> List[dict]:
    """The columns of «Наша цена»: every feed account of Avito, the site, the added channels (switched on)."""
    out = [{"id": channels.avito(a["id"]), "label": connections.display_name(conn, a["id"]), "account_id": a["id"]}
           for a in connections.list_feed_accounts(conn)]
    out.append({"id": channels.SITE, "label": "Сайт", "account_id": None})
    for row in channels.list_extra(conn):
        if row.get("enabled"):
            out.append({"id": channels.extra_key(row["id"]), "label": row["name"], "account_id": None})
    return out


def prices_at(conn, offer, purchase: Optional[float], settings, cols: List[dict], day: str) -> Dict[str, Optional[int]]:
    """Our price of one tyre in each column with `settings` and the purchase `purchase` (None: unknown — no price)."""
    out = {}
    if settings is None or purchase is None:
        return {c["id"]: None for c in cols}
    priced = dataclasses.replace(offer, base_price=float(purchase))
    for c in cols:
        try:
            if c["account_id"] is not None:
                eff = connections.effective_settings(conn, c["account_id"], settings)
            elif c["id"] == channels.SITE:
                eff = channels.site_settings(conn, settings, day=day)
            else:
                eff = channels.extra_settings(conn, c["id"], settings, day=day)
            out[c["id"]] = position_price(priced, eff)
        except Exception:                                      # a channel that cannot be counted for that day: no price, never a guess
            out[c["id"]] = None
    return out


def build(conn, offer, account_names: Optional[Dict[int, str]] = None) -> dict:
    """{"events": [...newest first], "cols": [...], "starts": {...}, "now": {...}} for the page «История цены»."""
    own_price_log.sync(conn)
    goods_id = offer.goods_id
    names = account_names or {a["id"]: a["name"] for a in connections.list_accounts(conn)}
    purchase = _Purchase(conn, goods_id, offer.base_price)
    versions = _Settings(conn)
    cols = channels_of(conn)
    small = int(getattr(offer, "diameter", 0) or 0) <= 17
    season = getattr(getattr(offer, "season", None), "value", "") or ""
    pkey = "%s|%s" % (offer.brand_key, season)
    events = []
    for at, was, price in purchase.changes:
        events.append({"at": at, "kind": "supplier", "what": "Закупка у поставщика", "was": _rub(was), "now": _rub(price), "author": "",
                       "source": "выгрузка поставщика"})
    for r in own_price_log.of_goods(conn, goods_id):
        who = r["author"]
        if r["note"].startswith("draft "):
            typed = [n for n in own_price_log.drafters(conn, r["note"][6:], goods_id) if n != who]
            if typed:
                who = "%s (внёс в черновик: %s)" % (who, ", ".join(typed))
        events.append({"at": msk(r["at"]), "kind": "own", "what": "Своя цена · %s" % names.get(r["account_id"], "аккаунт %d" % r["account_id"]),
                       "was": own_text(r["was"]), "now": own_text(r["now"]), "author": who, "source": r["source"],
                       "below": _below(r["now"], purchase.at(msk(r["at"])))})
    brand_start = ""
    for created, field, old, new, author, source, status in conn.execute(     # a planned % counts from when it was applied
            "SELECT COALESCE(NULLIF(applied_at, ''), created), field, old_value, new_value, author, source, status FROM brand_pricing_log WHERE pkey = ? AND status IN"
            " ('start', 'done') ORDER BY id", (pkey,)):
        if status == "start":
            brand_start = brand_start or created
            continue
        if field != FIELD[small]:
            continue
        events.append({"at": msk(created), "kind": "brand", "what": "Процент бренда (%s)" % ("до R17" if small else "от R18"),
                       "was": _pct(old), "now": _pct(new), "author": author, "source": "«Бренды и наценки»"})
    try:                                                      # «Распродажа поставщика» (2026-12-10): its start and its end
        sales = conn.execute("SELECT valid_from, sale_price, author, ended_day, ended_why, until_day FROM supplier_sale WHERE goods_id = ?"
                             " AND cancelled_at = '' ORDER BY id", (goods_id,)).fetchall()
    except Exception:
        sales = []
    for start, price, author, ended, why, until in sales:
        events.append({"at": start + "T00:00:00", "kind": "sale", "what": "Распродажа поставщика", "was": "",
                       "now": "закупка " + _rub(price) + (" до %s" % ".".join(reversed(until.split("-"))) if until else ""),
                       "author": author, "source": "«Изменения цен → Распродажа»"})
        if ended:
            events.append({"at": ended + "T23:59:59", "kind": "sale", "what": "Распродажа закончилась", "was": _rub(price), "now": why,
                           "author": "система", "source": "цикл"})
    events.sort(key=lambda e: e["at"], reverse=True)
    events = events[:SHOWN]
    for e in events:
        e["prices"] = prices_at(conn, offer, purchase.at(e["at"]), versions.at(_utc(e["at"])), cols, e["at"][:10])
    settings_start = own_price_log.started(conn)
    starts = {"supplier": purchase.since, "own": msk(settings_start) if settings_start else "", "brand": msk(brand_start) if brand_start else ""}
    return {"events": events, "cols": cols, "starts": starts, "purchase": purchase.last or offer.base_price}


def _below(value, purchase) -> bool:
    if not value or purchase is None or purchase <= 0:
        return False
    from .pricing import own_price
    kind = "price" if "price" in value else "pct"
    price = own_price(purchase, (kind, float(value[kind])))
    return price is not None and price < purchase


def own_text(value) -> str:
    if not value:
        return "по настройкам фида"
    if "pct" in value:
        return _pct(value["pct"]) + " к закупке"
    return "цена " + _rub(value["price"])


def below_rows(conn, raw: dict, offer_of) -> List[dict]:
    """«Своя цена ниже закупки» (the owner 2026-12-10): every applied own price of a feed account whose price is under today's purchase.
    `raw`: the active settings (the draft is not applied: not counted); `offer_of(goods_ids)` → {goods_id: offer} (today's unload, else the
    archive's last one). A row per position × account; who and when from the history of the settings (own_price_log)."""
    from .pricing import own_price
    own_price_log.sync(conn)
    feed = {a["id"]: connections.display_name(conn, a["id"]) for a in connections.list_feed_accounts(conn)}
    keys = []
    for key, value in (raw.get("price_overrides") or {}).items():
        account, _, goods = key.partition(":")
        if account.isdigit() and int(account) in feed and not goods.startswith("w-") and isinstance(value, dict) and value:
            keys.append((key, int(account), goods, value))
    offers = offer_of(sorted({g for _, _, g, _ in keys}))
    who = own_price_log.last_set(conn, [k for k, _, _, _ in keys])
    out = []
    for key, account, goods, value in keys:
        offer = offers.get(goods)
        cost = float(getattr(offer, "base_price", 0) or 0)
        if offer is None or cost <= 0:
            continue
        kind = "price" if "price" in value else "pct"
        price = own_price(cost, (kind, float(value[kind])))
        if price is None or price >= cost:
            continue
        set_by = who.get(key) or {}
        out.append({"key": key, "goods_id": goods, "code": offer.code, "name": offer.name_orig or offer.name, "account": feed[account],
                    "own": own_text(value), "price": price, "purchase": cost, "diff": round(cost - price, 2),
                    "at": msk(set_by["at"]) if set_by else "", "author": set_by.get("author", ""), "source": set_by.get("source", "")})
    out.sort(key=lambda r: (-r["diff"], r["name"], r["account"]))
    return out


def below_xlsx(rows: List[dict]) -> bytes:
    import io
    import openpyxl
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Ниже закупки"
    ws.append(["Позиция", "Код", "Аккаунт", "Своя цена", "Цена, ₽", "Закупка, ₽", "Разница, ₽", "Когда поставлена", "Кто", "Как"])
    for r in rows:
        ws.append([_cell(r["name"]), _cell(r["code"]), _cell(r["account"]), r["own"], r["price"], r["purchase"], r["diff"],
                   r["at"].replace("T", " "), _cell(r["author"]), _cell(r["source"])])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _cell(text) -> str:
    """A text cell of Excel never read as a formula («=…», «+…», «-…», «@…»)."""
    text = str(text or "")
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


# --- «Найти позицию» of «Изменения цен» (the owner 2026-12-12) ---------------------------------------------------------------------------

FOUND_MAX = 30     # positions listed for one query


def _code(text: str) -> str:
    """A code as typed: «И\TS77956» of a file of MIM → «TS77956» (km_files.code_of), the case aside."""
    return str(text or "").rsplit("\\", 1)[-1].strip().upper()


def search(conn, parsed, ref, query: str, limit: int = FOUND_MAX) -> List[dict]:
    """The positions a query names, for «Найти позицию»: the code of the position (RN, the id of the unload) or the supplier's code (TS…,
    «Код производителя») exactly first, then a part of a code (from 3 signs), then the name as the order's search finds it (order_search:
    any case, Russian or Latin, a usual misspelling). Every position the panel knows: today's unload, with a stock or not, and the base of
    those the supplier took away. [{"offer", "how": "код" / "часть кода" / "название", "gone": not in today's unload}]. Reading only."""
    from . import order_search
    text = " ".join(str(query or "").split())[:80]
    if not text:
        return []
    pool = order_search.every_offer(conn, parsed)
    code = _code(text)
    exact, part = [], []
    for offer in pool.offers.values():
        keys = (str(offer.goods_id or "").upper(), str(offer.code or "").upper())
        if code and code in keys:
            exact.append(offer)
        elif len(code) >= 3 and " " not in code and any(code in k for k in keys if k):
            part.append(offer)
    out, seen = [], set()

    def put(offer, how):
        if offer.goods_id not in seen and len(out) < limit:
            seen.add(offer.goods_id)
            out.append({"offer": offer, "how": how, "gone": offer.goods_id not in parsed.offers})

    for offer in sorted(exact, key=lambda o: (o.goods_id not in parsed.offers, -int(o.stock or 0))):
        put(offer, "код")
    for offer in sorted(part, key=lambda o: (o.goods_id not in parsed.offers, -int(o.stock or 0), o.name_orig or o.name)):
        put(offer, "часть кода")
    if not exact:
        for offer in order_search.find(conn, pool, ref, text, every=True):
            put(offer, "название")
    return out
