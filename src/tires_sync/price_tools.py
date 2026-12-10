"""«Изменения цен → Массовая правка цен» and «Выгрузка» (the owner 2026-12-10).

- A file of prices (код, цена) → «было → станет» → «Применить»: an own price of every feed account, with an end or none (own_price_end:
  one new settings version, the working draft kept, the journal; an end gives the previous price back).
- The positions of a filter (brand, season, R, a word) for the catalog's «Своя цена выбранным» (±% / ±₽ / «вернуть по настройкам»).
- The export of the positions with the fields chosen, .xlsx or .csv. COLUMNS is the one list of the fields (key, label, value of a row):
  the shared export component (feat/export-anywhere) takes it as it is when it lands."""
from __future__ import annotations

import csv
import dataclasses
import io
import re
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import connections

ROWS_MAX = 2000


# --- a file of prices ------------------------------------------------------------------------------------------------------------

def _num(text) -> Optional[float]:
    s = str(text or "").replace(" ", "").replace(" ", "").replace("₽", "").replace(",", ".").strip()
    return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None


def parse_prices(text: str) -> Tuple[List[dict], List[str]]:
    """[{"line", "code", "price"}]: the first cell is the code (or the article), the last number of the row the price of one tyre (whole
    rubles); a head row is skipped, a row not understood is told."""
    rows, bad = [], []
    for n, line in enumerate(str(text or "").splitlines(), 1):
        if not line.strip():
            continue
        if "\t" in line or ";" in line:
            cells = [c.strip() for c in (line.split("\t") if "\t" in line else line.split(";"))]
            cells = [c for c in cells if c]
        else:                                             # «TS72253 — 11 990»: the code is the first word, the price all after it
            head, _, rest = line.strip().partition(" ")
            rest = re.sub(r"^\s*[—–-]\s+", "", rest.strip()).replace("₽", "").strip()       # «— 11 990»; «-500» stays a minus
            cells = [head, rest] if re.fullmatch(r"\d{1,3}(\s\d{3})+|\d+(,\d+)?", rest) else [head, "?"] if rest else [head]
        price = _num(cells[-1]) if len(cells) >= 2 else None
        if price is None or not cells[0]:
            if n == 1:
                continue
            bad.append(line.strip()[:200])
            continue
        if price != int(price) or not 1 <= price <= 1_000_000:
            bad.append("%s — цена: целое число рублей от 1 до 1 000 000" % line.strip()[:150])
            continue
        rows.append({"line": n, "code": cells[0], "price": int(price)})
        if len(rows) > ROWS_MAX:
            raise ValueError("Не больше %d строк за раз." % ROWS_MAX)
    return rows, bad


def match_codes(rows: List[dict], offers: Dict[str, object]) -> List[dict]:
    """The position of each row: its number (goods id) first, else the supplier's code — one position only; a code two positions share
    is «неоднозначен» and the row is not applied."""
    by_id = {str(gid).upper(): gid for gid in offers}
    by_code: Dict[str, List[str]] = {}
    for gid, offer in offers.items():
        if getattr(offer, "code", ""):
            by_code.setdefault(str(offer.code).strip().upper(), []).append(gid)
    out = []
    for r in rows:
        key = r["code"].strip().upper()
        if key in by_id:
            out.append(dict(r, goods=by_id[key], ambiguous=0))
        else:
            found = by_code.get(key, [])
            out.append(dict(r, goods=found[0] if len(found) == 1 else None, ambiguous=len(found) if len(found) > 1 else 0))
    return out


def preview(conn, general, rows: List[dict], offers: Dict[str, object]) -> List[dict]:
    """«было → станет» of each row: our price now in each feed account, the price of the file after; below the purchase marked."""
    from .pricing import position_price
    import math
    accounts = connections.list_feed_accounts(conn)
    effs = {a["id"]: connections.effective_settings(conn, a["id"], general) for a in accounts}
    names = {a["id"]: connections.display_name(conn, a["id"]) for a in accounts}
    out = []
    for r in rows:
        line = dict(r, offer=None, accounts=[], below=0, needs="")
        if not r["goods"]:
            line["needs"] = ("код неоднозначен: %d позиции с таким кодом — укажите номер позиции" % r["ambiguous"] if r.get("ambiguous")
                             else "код не найден в выгрузке")
            out.append(line)
            continue
        offer = offers[r["goods"]]
        cost = float(offer.base_price or 0)
        line.update(offer=offer, purchase=cost, stock=offer.stock, below=int(math.ceil(cost - r["price"])) if cost > r["price"] else 0)
        for a in accounts:
            line["accounts"].append({"id": a["id"], "name": names[a["id"]],
                                     "was": position_price(offer, effs[a["id"]]), "now": r["price"]})
        out.append(line)
    return out


def fingerprint(lines: List[dict], until_day: str, until_stock: bool) -> str:
    import hashlib
    import json
    data = [(x["line"], x["goods"], x["price"], [(a["id"], a["was"]) for a in x["accounts"]]) for x in lines]
    return hashlib.sha1(json.dumps([until_day, bool(until_stock), data], ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def apply(conn, lines: List[dict], until_day: str, until_stock: bool, now: str, author: str) -> Optional[int]:
    """The own prices of the ready lines in every feed account at once (own_price_end.set_prices), with their end when one is given: the
    own price before comes back then."""
    from . import own_price_end
    prices = {"%d:%s" % (a["id"], x["goods"]): {"price": x["price"]} for x in lines if x["goods"] for a in x["accounts"]}
    if not prices:
        raise ValueError("Нет строк с найденным кодом.")
    return own_price_end.set_prices(conn, prices, now, author, "массовая правка цен (%d)" % len({x["goods"] for x in lines if x["goods"]}),
                                    until_day=until_day, until_stock=until_stock, source="массовая правка цен", keep_prev=True)


# --- the filter --------------------------------------------------------------------------------------------------------------------

def filtered(offers: Dict[str, object], q: str = "", brand: str = "", season: str = "", diameter: Optional[int] = None) -> List[object]:
    q, brand = q.strip().lower(), brand.strip().lower()
    out = []
    for offer in offers.values():
        if brand and brand not in (offer.brand_key or "").lower() and brand not in (offer.brand_raw or "").lower():
            continue
        if season and getattr(offer.season, "value", "") != season:
            continue
        if diameter and int(offer.diameter or 0) != diameter:
            continue
        if q and q not in ("%s %s %s" % (offer.name_orig or "", offer.name or "", offer.code or "")).lower():
            continue
        out.append(offer)
    return sorted(out, key=lambda o: (o.brand_key, o.diameter, o.name))


# --- the export -------------------------------------------------------------------------------------------------------------------

SEASONS = {"winter": "зима", "summer": "лето", "all": "всесезонные"}


def columns(conn, settings) -> List[Tuple[str, str, Callable]]:
    """(key, label, value of an offer) of every field the export may take; «наша цена» one column per feed account and the site."""
    from . import channels, supplier_sale
    from .pricing import position_price
    from .settings_store import get_active
    raw = get_active(conn)[1]
    own = raw.get("price_overrides") or {}
    accounts = connections.list_feed_accounts(conn)
    effs = {a["id"]: connections.effective_settings(conn, a["id"], settings) for a in accounts}
    try:
        site = channels.site_settings(conn, settings)
    except Exception:                                       # no site settings: no column of it
        site = None
    sales = {s["goods_id"]: s for s in supplier_sale.list_sales(conn, 5000) if not s["ended_day"]}
    on_sale = supplier_sale.active_ids(conn)

    names = {a["id"]: connections.display_name(conn, a["id"]) for a in accounts}

    def own_text(o):
        from .panel.service import own_price_text
        texts = ["%s: %s" % (names[a["id"]], own_price_text(own["%d:%s" % (a["id"], o.goods_id)]))
                 for a in accounts if "%d:%s" % (a["id"], o.goods_id) in own]
        return "; ".join(texts)

    cols = [("brand", "Бренд", lambda o: o.brand_raw or o.brand_key), ("model", "Модель", lambda o: o.model_raw),
            ("size", "Размер", lambda o: "%s/%s R%s" % (o.width, o.height, o.diameter)), ("season", "Сезон", lambda o: SEASONS.get(o.season.value, "")),
            ("code", "Код", lambda o: o.code), ("goods_id", "Номер позиции", lambda o: o.goods_id), ("name", "Название", lambda o: o.name_orig or o.name),
            ("stock", "Остаток поставщика", lambda o: o.stock), ("purchase", "Закупка, ₽", lambda o: o.base_price)]
    for a in accounts:
        cols.append(("price_%d" % a["id"], "Наша цена: %s" % connections.display_name(conn, a["id"]),
                     lambda o, e=effs[a["id"]]: position_price(o, e)))
    if site is not None:
        cols.append(("price_site", "Наша цена: Сайт", lambda o: position_price(o, site)))
    cols += [("own", "Своя цена", own_text),
             ("sale", "Распродажа, цена", lambda o: sales[o.goods_id]["sale_price"] if o.goods_id in on_sale and o.goods_id in sales else "")]
    return cols


DEFAULT = ("brand", "model", "size", "code", "stock", "purchase", "own", "sale")


def export_spec(cols):
    """«Выгрузка» as the common «Выгрузить» (export_any, 2026-12-10): the same fields; ticked by default DEFAULT and every «Наша цена»
    (as the page of before), in the order of `cols`. The purchase is money; the page itself is the right on money's only."""
    from . import export_any
    from .export_any import MONEY, OFFICE, Field
    fields = [Field(k, label, MONEY if k == "purchase" else OFFICE, 18) for k, label, _fn in cols]
    default = tuple(k for k, _l, _f in cols if k in DEFAULT or k.startswith("price_"))
    return export_any.Spec("prices", "Цены", fields, default=default, filename="prices")


def export_rows(cols, offers, keys):
    """A dict a position of only the keys asked (each «Наша цена» is a count of its own)."""
    wanted = [(k, fn) for k, _l, fn in cols if k in set(keys)]
    for o in offers:
        yield {k: fn(o) for k, fn in wanted}


def table(cols, offers: Iterable[object], keys: Iterable[str]) -> Tuple[List[str], List[list]]:
    chosen = [c for c in cols if c[0] in set(keys)]
    return [c[1] for c in chosen], [[c[2](o) for c in chosen] for o in offers]


def _cell(value):
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return "" if value is None else value


def to_xlsx(head: List[str], rows: List[list]) -> bytes:
    import openpyxl
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Цены"
    ws.append(head)
    for r in rows:
        ws.append([_cell(v) for v in r])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def to_csv(head: List[str], rows: List[list]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(head)
    for r in rows:
        w.writerow([_cell(v) for v in r])
    return out.getvalue().encode("utf-8-sig")
