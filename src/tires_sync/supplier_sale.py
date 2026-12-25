"""«Распродажа поставщика» (the owner 2026-12-10): MIM sends a list of positions sold off at a lower price until their stock ends.

- The list is pasted as MIM sends it: «название<TAB>скидка %<TAB>базовая цена<TAB>цена распродажи» (parse); each row is found in the
  catalog as «Списание КМ» finds a tyre (km_files.key: the brand in any spelling, the size, the model words), a code of the catalog first.
- «Применить» (apply) registers each position: from «Распродажа с» on, while its sale is not ended, THE purchase of it is the sale price
  (purchase_of — the one function the order's money, the sales, the Google sheet and «Списание КМ» read through calc_terms.pricing_of).
  The owner's rule for its money: no bonus, no discount of the brand; our ЕЖ stays (calc_terms.profit_parts, `clearance`).
- The price for the buyer: by the markups of the settings from the sale price as from a purchase («markup»), or a price typed by hand
  («manual»), as an own price of every feed account that ends by itself when the supplier's stock of it ends (own_price_end); «keep»:
  an own price already set stays as it is (the owner: TS72253 keeps its 11 955 ₽), only the purchase is the sale one.
Nothing of the prices changes before «Применить» of the preview «было → станет»."""
from __future__ import annotations

import dataclasses
import json
import re
from typing import Dict, Iterable, List, Optional, Tuple

from . import connections

MODES = ("markup", "manual", "keep")
MODE_NAMES = {"markup": "от цены распродажи по настройкам", "manual": "своя цена вручную", "keep": "оставить свою цену как есть"}
ROWS_MAX = 500
FILE_MAX = 5_000_000
SALE_ATTR = "sales"            # the register on calc_terms.pricing_of(conn): {goods_id: [(from_day, until_day or "", sale_price)]}


# --- the list of MIM ---------------------------------------------------------------------------------------------------------------

def _num(text) -> Optional[float]:
    s = str(text or "").replace(" ", "").replace(" ", "").replace("₽", "").replace("%", "").replace(",", ".").strip()
    if not re.fullmatch(r"-?\d+(\.\d+)?", s):
        return None
    return float(s)


def parse(text: str) -> Tuple[List[dict], List[str]]:
    """The rows of a pasted list: [{"line", "name", "discount", "base", "sale"}] and the lines not understood (a head row is skipped).
    The columns are split by tabs (as a table copies), else by two spaces or more; the last three are the discount, the base price, the
    sale price; a row with two numbers only has no discount."""
    rows, bad = [], []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        parts = [p.strip() for p in (line.split("\t") if "\t" in line else re.split(r"\s{3,}", line.strip()))]
        parts = [p for p in parts if p != ""]
        nums = []
        while parts and _num(parts[-1]) is not None and len(nums) < 3:
            nums.insert(0, _num(parts.pop()))
        name = " ".join(parts).strip()
        if len(nums) == 2:
            nums.insert(0, None)
        if not name or len(nums) != 3 or not nums[2] or nums[2] <= 0:
            if n == 1 and not any(_num(p) for p in line.split("\t")[1:]):
                continue                                         # the head row «Наименование / Скидка, % / Цена / Цена распр»
            bad.append(line.strip()[:200])
            continue
        rows.append({"line": n, "name": name, "discount": nums[0], "base": nums[1], "sale": round(nums[2], 2)})
        if len(rows) > ROWS_MAX:
            raise ValueError("Не больше %d строк за раз." % ROWS_MAX)
    return rows, bad


def file_text(data: bytes, name: str) -> str:
    """A file of the sale as the pasted text (a row a line, the cells by tabs): .xlsx (the first sheet), .csv / .tsv / .txt (UTF-8 or
    Windows-1251; «;», tab or «,» between the cells)."""
    lower = str(name or "").lower()
    if lower.endswith((".xlsx", ".xlsm")):
        import io
        from .km_files import TABLE_UNZIP_MAX, unzip_too_big
        if unzip_too_big(data, TABLE_UNZIP_MAX):                                    # before openpyxl (audit 2026-12-23)
            raise ValueError("Файл распаковывается больше чем в 400 МБ: это не таблица выгрузки, файл не принят.") from None
        try:
            import openpyxl
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:                                  # zip, xml, openpyxl: not a table of Excel
            raise ValueError("Файл не читается как таблица Excel (.xlsx).") from None
        lines = []
        for row in book.worksheets[0].iter_rows(values_only=True):
            cells = ["" if c is None else (("%.2f" % c).rstrip("0").rstrip(".") if isinstance(c, float) else str(c)) for c in row]
            if any(c.strip() for c in cells):
                lines.append("\t".join(c.replace("\t", " ").strip() for c in cells))
            if len(lines) > ROWS_MAX + 1:
                break
        return "\n".join(lines)
    if not lower.endswith((".csv", ".tsv", ".txt")):
        raise ValueError("Файл: .xlsx, .csv или .tsv.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1251", errors="replace")
    import csv
    sample = text[:4000]
    delim = "\t" if "\t" in sample else ";" if sample.count(";") >= sample.count(",") else ","
    return "\n".join("\t".join(c.strip() for c in row) for row in csv.reader(text.splitlines(), delimiter=delim) if any(c.strip() for c in row))


def _index(offers: Dict[str, object], brands: Dict[str, str]) -> Tuple[Dict[str, List[str]], Dict[str, str]]:
    from . import km_files
    by_key, by_code = {}, {}
    for gid, offer in offers.items():
        for name in {offer.name_orig or "", offer.name or ""}:
            k = km_files.key(name, brands)
            if k:
                by_key.setdefault(k, [])
                if gid not in by_key[k]:
                    by_key[k].append(gid)
        if offer.code:
            by_code[str(offer.code).strip().upper()] = gid
    return by_key, by_code


def match(rows: List[dict], offers: Dict[str, object], brands: Optional[Dict[str, str]] = None) -> List[dict]:
    """Each row with its positions of the catalog: a code of the catalog in the row first (TS…, the supplier's code), else the name
    (km_files.key). "found": the goods ids (one: clear; several: the owner picks; none: not found), "how": code / name / ""."""
    from . import km_files
    brands = km_files.BRANDS if brands is None else brands
    by_key, by_code = _index(offers, brands)
    out = []
    for r in rows:
        found, how = [], ""
        for token in re.findall(r"[A-Za-zА-Яа-я]*\d{4,}", r["name"]):
            gid = by_code.get(token.upper())
            if gid:
                found, how = [gid], "code"
                break
        if not found:
            found = list(by_key.get(km_files.key(r["name"], brands), []))
            how = "name" if found else ""
        out.append(dict(r, found=sorted(found, key=lambda g: (-(getattr(offers[g], "stock", 0) or 0), g)), how=how))
    return out


# --- the register: THE purchase of a position ------------------------------------------------------------------------------------

def register(conn) -> Dict[str, List[Tuple[str, str, float]]]:
    out = {}
    try:
        rows = conn.execute("SELECT goods_id, valid_from, ended_day, until_day, sale_price FROM supplier_sale WHERE cancelled_at = ''"
                            " ORDER BY id").fetchall()
    except Exception:                                    # a base made before the table: no sales
        return {}
    for gid, start, end, until, price in rows:
        last = min([d for d in (end, until) if d] or [""])          # the stock ended, or «до даты»: whichever comes first
        out.setdefault(str(gid), []).append((start or "", last, float(price)))
    return out


def attach(conn, pricing):
    """calc_terms.pricing_of: the register rides on the pricing every caller already passes (an attribute; the dict itself unchanged)."""
    try:
        setattr(pricing, SALE_ATTR, register(conn))
    except AttributeError:
        pass
    return pricing


def sale_price(pricing, goods_id, day: Optional[str]) -> Optional[float]:
    """The sale price of the position on `day` (an ISO day): the latest sale whose «с» is not after the day and that did not end before it.
    None: no sale then (or no day, no register)."""
    sales = getattr(pricing, SALE_ATTR, None) if pricing is not None else None
    if not sales or not goods_id or not day:
        return None
    day = str(day)[:10]
    found = None
    for start, end, price in sales.get(str(goods_id), ()):
        if start <= day and (not end or day <= end):
            found = price
    return found


HAND = 2                                  # order_item.purchase_manual: the purchase typed by a person in the order's card (the owner 2026-12-12)


def is_hand(item) -> bool:
    """The position's purchase was typed by a person in the card («вручную», orders.set_purchase): it beats the supplier's sale."""
    try:
        return int((item or {}).get("purchase_manual") or 0) == HAND
    except (TypeError, ValueError, AttributeError):
        return False


def is_marked(item) -> bool:
    """«Распродажа» marked by hand on the order's position (orders.set_sale_mark, the owner 2026-12-25): bought at a sale of the supplier
    that is not in the list of the panel — no bonus, no discount of the brand; ЕЖ stays."""
    try:
        return int((item or {}).get("sale_mark") or 0) == 1
    except (TypeError, ValueError, AttributeError):
        return False


def purchase_of(pricing, goods_id, day: Optional[str], purchase: float, hand: bool = False, marked: bool = False) -> Tuple[float, bool]:
    """THE purchase of one tyre of a position (the owner 2026-12-10): the sale price while its supplier's sale holds on the day, else the
    purchase given (the order's, the unload's). (purchase, clearance: True — a sale position, no bonus nor discount, ЕЖ stays).
    `hand`: the purchase was typed by a person in the order (is_hand, the owner 2026-12-12) — it is THE purchase, the sale price never
    replaces it; the clearance stays as the sale says (a sale position of MIM gives no bonus whoever typed its price)."""
    price = sale_price(pricing, goods_id, day)
    if hand and float(purchase or 0) > 0:
        return float(purchase), (price is not None and price > 0) or bool(marked)
    if price is not None and price > 0:
        return float(price), True
    return float(purchase or 0), bool(marked)       # `marked`: «Распродажа» by hand (is_marked) — its own purchase, no bonus


def active_ids(conn) -> set:
    """The positions whose sale holds now (the badge «Распродажа» and the filter of the catalog)."""
    try:
        from datetime import datetime, timedelta
        today = (datetime.utcnow() + timedelta(hours=3)).date().isoformat()
        return {r[0] for r in conn.execute("SELECT DISTINCT goods_id FROM supplier_sale WHERE cancelled_at = '' AND ended_day = ''"
                                           " AND (until_day = '' OR until_day >= ?)", (today,))}
    except Exception:
        return set()


def list_sales(conn, limit: int = 500) -> List[dict]:
    cols = ("id", "goods_id", "code", "name", "list_name", "discount_pct", "base_price", "sale_price", "mode", "own_price", "valid_from",
            "created", "author", "ended_day", "ended_why", "batch", "until_day", "until_stock", "stock_at_start")
    return [dict(zip(cols, r)) for r in conn.execute("SELECT %s FROM supplier_sale WHERE cancelled_at = '' ORDER BY id DESC LIMIT ?"
                                                    % ", ".join(cols), (int(limit),))]


# --- the preview and «Применить» --------------------------------------------------------------------------------------------------

def markup_prices(conn, general, offer, sale: float) -> Dict[int, Optional[int]]:
    """The price of one tyre by the markups of the settings from the sale price as from a purchase, in each feed account (its corrections
    too; its own prices aside). None: the brand has no markup — a price by hand is needed."""
    from .pricing import position_price
    priced = dataclasses.replace(offer, base_price=float(sale))
    out = {}
    for account in connections.list_feed_accounts(conn):
        eff = connections.effective_settings(conn, account["id"], general)
        out[account["id"]] = position_price(priced, dataclasses.replace(eff, own_prices={}))
    return out


def preview(conn, general, rows: List[dict], offers: Dict[str, object], choices: Dict[int, dict]) -> List[dict]:
    """«было → станет» of each matched row. `choices` {line: {"goods": id, "mode", "price"}} from the form (a row not chosen yet: the
    defaults — the only position found; «keep» when it has an own price already, else «markup» when the markup gives a price, else
    «manual»). Each line: the position, the purchase of the unload, the sale price, our price now and after in each feed account."""
    from .pricing import position_price
    accounts = connections.list_feed_accounts(conn)
    own_now = general.price_overrides
    out = []
    for r in rows:
        line = dict(r, goods=None, offer=None, mode="", price=None, accounts=[], needs="", own=False)
        choice = choices.get(r["line"]) or {}
        goods = choice.get("goods") if choice.get("goods") in r["found"] else (r["found"][0] if len(r["found"]) == 1 else None)
        if goods is None:
            line["needs"] = "не найдена в каталоге" if not r["found"] else "найдено несколько: выберите позицию"
            out.append(line)
            continue
        offer = offers[goods]
        own = any(("%d:%s" % (a["id"], goods)) in own_now for a in accounts)
        marked = markup_prices(conn, general, offer, r["sale"])
        mode = choice.get("mode") if choice.get("mode") in MODES else ("keep" if own else "markup" if all(v for v in marked.values()) else "manual")
        price = choice.get("price")
        if price and mode == "markup":                       # a price corrected by hand in the table: it is the price
            mode = "manual"
        line.update(goods=goods, offer=offer, mode=mode, price=price, own=own, purchase=float(offer.base_price or 0), stock=offer.stock)
        for a in accounts:
            eff = connections.effective_settings(conn, a["id"], general)
            was = position_price(offer, eff)
            if mode == "keep":
                new = was
            elif mode == "manual":
                new = int(price) if price else None
            else:
                new = marked.get(a["id"])
            line["accounts"].append({"id": a["id"], "name": connections.display_name(conn, a["id"]), "was": was, "now": new})
        if mode == "manual" and not price:
            line["needs"] = "введите цену"
        elif mode == "markup" and not all(x["now"] for x in line["accounts"]):
            line["needs"] = "у бренда нет наценки: выберите «своя цена вручную»"
        out.append(line)
    return out


def fingerprint(lines: List[dict], valid_from: str, until_day: str = "", until_stock: bool = True) -> str:
    import hashlib
    data = [(x["line"], x["goods"], x["mode"], x["sale"], x.get("stock"), [(a["id"], a["was"], a["now"]) for a in x["accounts"]]) for x in lines]
    return hashlib.sha1(json.dumps([valid_from, until_day, bool(until_stock), data], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def apply(conn, lines: List[dict], valid_from: str, now: str, author: str, until_day: str = "", until_stock: bool = True) -> dict:
    """«Применить»: the sale of every ready line into the register and, for «markup» / «manual», its own price in every feed account
    with the end «пока не закончится остаток поставщика» (own_price_end.set_prices: one new settings version, the working draft kept).
    {"sales": n, "prices": n, "version": id or None}."""
    from . import own_price_end
    ready = [x for x in lines if x["goods"] and not x["needs"]]
    if not ready:
        raise ValueError("Нет готовых строк: найдите позиции и выберите цену.")
    batch = now
    prices, ends = {}, []
    for x in ready:
        if x["mode"] == "keep":
            continue
        for a in x["accounts"]:
            key = "%d:%s" % (a["id"], x["goods"])
            prices[key] = {"price": int(a["now"])}
            ends.append(key)
    if conn.in_transaction:
        conn.commit()
    from .settings_store import get_active
    conn.execute("BEGIN IMMEDIATE")                       # the prices, their ends and the sales: all or nothing
    try:
        prev = {k: v for k, v in (get_active(conn)[1].get("price_overrides") or {}).items() if k in prices}   # back when the sale ends
        vid = None
        if prices:
            vid = own_price_end.change_prices(conn, prices, now, author, "распродажа поставщика (%d)" % len(ready))
            for key, value in prices.items():
                own_price_end.set_end(conn, key, value, until_day, until_stock, now, author, "распродажа поставщика", prev=prev.get(key))
        for x in ready:
            offer = x["offer"]
            conn.execute("UPDATE supplier_sale SET ended_day = ?, ended_why = 'заменена новым списком' WHERE goods_id = ? AND ended_day = ''"
                         " AND cancelled_at = ''", (valid_from, x["goods"]))
            conn.execute("INSERT INTO supplier_sale (goods_id, code, name, list_name, discount_pct, base_price, sale_price, mode, own_price,"
                         " valid_from, created, author, batch, until_day, until_stock, stock_at_start) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (x["goods"], offer.code or "", offer.name_orig or offer.name, x["name"], x["discount"], x["base"], x["sale"], x["mode"],
                          json.dumps({str(a["id"]): a["now"] for a in x["accounts"]}, ensure_ascii=False), valid_from, now, author, batch,
                          until_day, 1 if until_stock else 0, int(getattr(offer, "stock", 0) or 0)))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "supplier_sale_applied", json.dumps({
            "positions": len(ready), "prices": len(prices), "version": vid, "from": valid_from,
            "lines": ["%s: %s ₽, %s" % (x["offer"].code or x["goods"], x["sale"], MODE_NAMES[x["mode"]]) for x in ready][:200]},
            ensure_ascii=False)))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {"sales": len(ready), "prices": len(prices), "version": vid}


def affected_orders(conn, goods_ids: Iterable[str], valid_from: str, today: str) -> List[dict]:
    """The orders made from `valid_from` to yesterday with these positions: a past «Распродажа с» changes their purchase (the card, the
    Google sheet, «Списание КМ»; the sales already written stay as written). Shown in «было → станет» before «Применить»."""
    from . import calc_terms
    ids = sorted({str(g) for g in goods_ids})
    if not ids or not valid_from or valid_from >= today:
        return []
    out = []
    for at in range(0, len(ids), 500):
        part = ids[at:at + 500]
        for r in conn.execute("SELECT i.order_id, i.goods_id, i.qty, i.supplier_price, c.created_at, c.webmim_number, c.webmim_id"
                              " FROM order_item i JOIN order_card c ON c.id = i.order_id WHERE i.goods_id IN (%s) ORDER BY c.created_at"
                              % ",".join("?" * len(part)), part):
            day = calc_terms.order_day(conn, {"id": r[0], "created_at": r[4], "webmim_id": r[6], "webmim_number": r[5]})   # as purchase_of
            if valid_from <= day < today:
                out.append({"order_id": r[0], "goods_id": r[1], "qty": r[2], "was": r[3], "created": day, "number": r[5] or ""})
    return out


def end_sales(conn, goods_ids: Iterable[str], day: str, why: str) -> int:
    """The sales of these positions end on `day` (the stock ended): from the next day the purchase is the unload's again."""
    ids = sorted({str(g) for g in goods_ids})
    if not ids:
        return 0
    n = 0
    for at in range(0, len(ids), 500):
        part = ids[at:at + 500]
        n += conn.execute("UPDATE supplier_sale SET ended_day = ?, ended_why = ? WHERE ended_day = '' AND cancelled_at = '' AND goods_id IN (%s)"
                          % ",".join("?" * len(part)), [day, why] + part).rowcount
    return n
