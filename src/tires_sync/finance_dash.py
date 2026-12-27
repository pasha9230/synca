"""«Аналитика → Дашборд» (the owner 2026-11-30, ТЗ «Финансы» §5, §7): the main figures of a period against the period before of the same
length, the weekly chart, the tops, the points and the accounts, the slices and the signals «Точки роста и просадки». The owner and the
partner only (panel/routes_finance_dash). Read only: nothing here writes to the orders, the prices, the feed or Avito; the one write is the
thresholds of the signals (app_state SIGNALS_KEY).

The figures come from the counts that are already in the panel, never a formula of their own:
- the sales, as «Раздел прибыли» takes them (finance_split.compute): the days of a period the owner checked and imported — its rows
  (finance_verified_row, «Продано»); the other days — the panel's sales (order_report._counted: at WebMIM's price, reversed ones left out).
  The turnover is the sum of the sale, «наценка» is the margin of the analytics (order_report), as the profit of «Раздел прибыли»;
- the expenses of «Расходы» of the period and the corrections of «Раздел прибыли», as finance_split.compute takes them (an import's own on
  its days; the points' accrual of «Выплаты точкам» by itself — finance_split.period_expenses) and shares them: an account's own, the payments to the points by the tyres the points are paid for, the common ones by the
  tyres sold (finance_split.target, finance_split._ratio). A slice other than the account gets the expenses of each account by its share of
  that account's tyres sold (a brand that sold half the tyres of an account carries half of its expenses);
- the net profit = «наценка» − the expenses + the corrections (= «чистая прибыль» of «Раздел прибыли» for the same days);
- «невыкуп» and «отмена»: the orders of the panel whose stage is «Отмена» or «На ОТХ», by «Реализация» of the table (order_sheet.realization:
  «Н» — the tyres came and the client refused, «О» — cancelled before), on the day they entered that stage; an imported day — the rows of the
  file («Невыкуп», «Отмена»). The share is of the tyres of the period: sold + refused + cancelled; none sold (in the period, the slice or
  the point) — no share («—», «нет продаж за период») and no signal of it;
- Avito by account: what Avito took (ad_spend_day, «Аналитика рекламы»), by «Подпись в таблице заказов» of the account; an account without
  any reading of Avito — the expenses of the articles «Авито…» that lie on it;
- the payments to the points: by the rule of the points' income (order_report.build: issue, bonuses, KPI, corrections), per tyre sold.

What the base cannot tell is said, never guessed: a sale without a size in its name or in the catalog has no size («—»); an imported row has no
manager (the file has none)."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import finance, finance_split

SLICES = {"account": "Аккаунт Авито", "manager": "Менеджер", "point": "Точка", "brand": "Бренд", "model": "Модель", "size": "Размер",
          "diameter": "Диаметр", "season": "Сезон"}
SEASON_NAMES = {"winter": "Зима", "summer": "Лето", "all": "Всесезон"}
PERIODS = {"week": "Неделя", "month": "Месяц", "custom": "Свой"}
# «Сравнить с» (Дашборд 2.0, the owner 2026-12-25 «ДА, делай»): the period right before, the same days a month back, or none
COMPARE = {"prev": "Прошлым периодом", "month": "Теми же днями месяц назад", "none": "Не сравнивать"}
NONE = "—"
NO_MANAGER = "не указан"
SIGNALS_KEY = "finance_dash_signals"
# the thresholds agreed with the administrator 2026-11-30 (ТЗ §6 п.5): what the page shows without settings
DEFAULTS = {"drop_pct": 20.0, "refuse_pp": 5.0, "avito_growth_pct": 25.0, "low_margin_pct": 30.0, "brand_share_pct": 40.0,
            "hot_sizes": 10, "min_point_tyres": 8}
LIMITS = {"drop_pct": (1, 100), "refuse_pp": (1, 100), "avito_growth_pct": (1, 1000), "low_margin_pct": (1, 100), "brand_share_pct": (1, 100),
          "hot_sizes": (1, 50), "min_point_tyres": (1, 1000)}
SETTING_NAMES = {"drop_pct": "Падение продаж недели к прошлой, %", "refuse_pp": "Невыкуп точки выше среднего, п.п.",
                 "avito_growth_pct": "Рост Авито на 1 шину у аккаунта, %", "low_margin_pct": "«Низкая» наценка: ниже средней на, %",
                 "brand_share_pct": "Доля одного бренда в продажах, %", "hot_sizes": "Ходовые размеры: сколько первых по продажам",
                 "min_point_tyres": "Невыкуп точки: не меньше шин за период"}
WEEKS_MIN = 8               # the chart shows at least these weeks, the last one holding the end of the period
TOP = 10
MAX_DAYS = 366              # a custom period: at most a year (the weeks of the chart, the period before)
MIN_YEAR = 2020
SIZE = re.compile(r"(\d{3})\s*[/\\ ]\s*(\d{2})\s*(?:Z?R|/|\s)\s*(\d{2})", re.I)
AVITO_ARTICLE = re.compile(r"^\s*авито", re.I)


# ---- the thresholds -----------------------------------------------------------------------------------------------------------------------

def signal_settings(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SIGNALS_KEY,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except ValueError:
        saved = {}
    out = dict(DEFAULTS)
    for key, value in (saved if isinstance(saved, dict) else {}).items():
        if key in DEFAULTS and isinstance(value, (int, float)) and not isinstance(value, bool):
            low, high = LIMITS[key]
            if low <= value <= high:
                out[key] = type(DEFAULTS[key])(value)
    return out


def save_signal_settings(conn, form: Dict[str, str], now: str, author: str) -> dict:
    """The thresholds from the form; a value out of its limits is refused, nothing saved."""
    out = {}
    for key, default in DEFAULTS.items():
        raw = str(form.get(key, "")).strip().replace(",", ".")
        try:
            value = float(raw)
        except ValueError:
            raise finance.FinanceError("%s: напишите число." % SETTING_NAMES[key])
        low, high = LIMITS[key]
        if not low <= value <= high or (isinstance(default, int) and value != int(value)):
            raise finance.FinanceError("%s: %s от %s до %s." % (SETTING_NAMES[key], "целое число" if isinstance(default, int) else "число",
                                                                 low, high))
        out[key] = type(default)(value)
    old = signal_settings(conn)
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (SIGNALS_KEY, json.dumps(out)))
    changed = ["%s: %s → %s" % (SETTING_NAMES[k], _num(old[k]), _num(out[k])) for k in DEFAULTS if old[k] != out[k]]
    if changed:
        finance._event(conn, now, author, "dash", 0, "settings", "Пороги сигналов дашборда: " + "; ".join(changed))
    conn.commit()
    return out


def _num(value) -> str:
    return ("%g" % value).replace(".", ",")


# ---- the period -----------------------------------------------------------------------------------------------------------------------------

def period(kind: str, today: str, start: str = "", end: str = "") -> Tuple[str, str, str]:
    """(kind, start, end): «week» — the 7 days up to today; «month» — from the 1st of this month to today; «custom» — the days chosen (a
    wrong day: the month). No kind with both days given (a link `?from=…&to=…`, 2026-12-01): «custom»."""
    if not kind and start and end:
        kind = "custom"
    if kind == "custom":
        try:
            a, b = sorted((date.fromisoformat(start[:10]), date.fromisoformat(end[:10])))
            if a.year >= MIN_YEAR and (b - a).days < MAX_DAYS:
                return "custom", a.isoformat(), b.isoformat()
        except ValueError:
            pass
        kind = "month"
    if kind == "week":
        return "week", (date.fromisoformat(today) - timedelta(days=6)).isoformat(), today
    return "month", today[:8] + "01", today


def previous(start: str, end: str) -> Tuple[str, str]:
    """The period of the same length right before."""
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    days = (b - a).days + 1
    return (a - timedelta(days=days)).isoformat(), (a - timedelta(days=1)).isoformat()


def month_back(start: str, end: str) -> Tuple[str, str]:
    """The same days a month back (a day the month has not: its last day): 01–25.12 → 01–25.11, 31.03 → 28.02 (29.02)."""
    def back(day: str) -> str:
        d = date.fromisoformat(day)
        y, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
        last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
        return date(y, m, min(d.day, last)).isoformat()
    return back(start), back(end)


def compare_mode(value) -> str:
    return value if value in COMPARE else "prev"


def days_of(start: str, end: str) -> int:
    return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1


# ---- the facts: one row per sale (or a loss) with every slice ------------------------------------------------------------------------------

def size_of(*texts) -> str:
    for text in texts:
        found = SIZE.search(str(text or ""))
        if found:
            return "%s/%s R%s" % found.groups()
    return NONE


def _brand(key: str) -> str:
    return re.sub(r"^S\d+:", "", str(key or "")) or NONE


def _catalog(conn, goods_ids: Iterable[str]) -> Dict[str, dict]:
    """goods → {brand, model, size} of the supplier's card (catalog_item), for the sales whose name tells less."""
    wanted = sorted({str(g) for g in goods_ids if g})
    out: Dict[str, dict] = {}
    for i in range(0, len(wanted), 500):
        part = wanted[i:i + 500]
        for goods, data in conn.execute("SELECT goods_id, data FROM catalog_item WHERE goods_id IN (%s)" % ",".join("?" * len(part)), part):
            try:
                d = json.loads(data)
            except ValueError:
                continue
            size = "%s/%s R%s" % (d.get("width"), d.get("height"), d.get("diameter")) if d.get("width") and d.get("height") and d.get("diameter") else NONE
            out[goods] = {"brand": str(d.get("brand_raw") or ""), "model": str(d.get("model_raw") or ""), "size": size}
    return out


def _cards(conn, order_ids: Iterable[int]) -> Dict[int, dict]:
    """order → {responsible, point}: who is responsible for it and its point now."""
    wanted = sorted({int(o) for o in order_ids if o})
    out: Dict[int, dict] = {}
    for i in range(0, len(wanted), 500):
        part = wanted[i:i + 500]
        for oid, resp, point in conn.execute("SELECT c.id, c.responsible, p.name FROM order_card c LEFT JOIN point p ON p.id = c.point_id "
                                             "WHERE c.id IN (%s)" % ",".join("?" * len(part)), part):
            out[oid] = {"responsible": resp or "", "point": point or ""}
    return out


def _labels(conn, data: dict, order_ids: Iterable[int], cache: Dict[int, str]) -> Dict[int, str]:
    """order → the account of «Раздел прибыли» (finance_split._order_labels, then account_of)."""
    missing = [o for o in set(order_ids) if o and o not in cache]
    if missing:
        for oid, label in finance_split._order_labels(conn, missing).items():
            cache[oid] = finance_split.account_of(data, label)
    return cache


def _inside(batches: List[dict]) -> Callable[[str], Optional[int]]:
    def inside(day: str) -> Optional[int]:
        for b in batches:
            if b["start"] <= day <= b["end"]:
                return b["id"]
        return None
    return inside


def facts(conn, start: str, end: str) -> dict:
    """Everything the page counts for the days start..end (both included): {"sales": [...], "losses": [...], "expenses": [...],
    "adjusts": [...], "pay": {(day, account): tyres the points are paid for}}. A row of a sale: day, account, manager, point, brand,
    model, size, diameter, season, pieces, revenue, profit, order (a key: one order = one key)."""
    from . import order_report, order_sheet, sales as sales_store
    data = finance_split.settings(conn)
    batches = [b for b in finance_split.imports(conn) if b["start"] <= end and b["end"] >= start]
    inside = _inside(batches)
    label_cache: Dict[int, str] = {}
    out_sales, out_losses = [], []
    pay: Dict[Tuple[str, str], int] = {}
    file_sold: Dict[Tuple[str, str], int] = {}                             # (day, account) → «продано, шт» of the file, every row
    # the checked periods: the owner's rows
    for b in batches:
        for r in finance_split.verified_rows(conn, b["id"]):
            if not start <= r["day"] <= end:
                continue
            account = finance_split.account_of(data, r["account"])
            size = size_of(r["size"])
            common = {"day": r["day"], "account": account, "manager": NO_MANAGER, "point": r["point"] or NONE, "brand": r["brand"] or NONE,
                      "model": r["model"] or NONE, "size": size, "diameter": size.rsplit("R", 1)[-1] if size != NONE else NONE,
                      "season": NONE, "order": "f%d:%d" % (b["id"], r["line"])}
            if r["pay_qty"]:
                pay[(r["day"], account)] = pay.get((r["day"], account), 0) + int(r["pay_qty"])
            file_sold[(r["day"], account)] = file_sold.get((r["day"], account), 0) + int(r["sold_qty"] or 0)   # every row, as compute
            if r["result"] == finance_split.SOLD_RESULT:
                out_sales.append(dict(common, pieces=int(r["sold_qty"]), revenue=float(r["sum_sale"]), profit=float(r["profit"]), file=True))
            elif r["code"] in (order_sheet.NOT_BOUGHT, order_sheet.CANCELLED):
                out_losses.append(dict(common, kind="refuse" if r["code"] == order_sheet.NOT_BOUGHT else "cancel", pieces=int(r["qty"] or 0),
                                       amount=float(r["sum_sale"] or 0)))
    # the panel's sales on the other days
    rows = [r for r in order_report._counted(conn, sales_store.list_sales(conn, start, end)) if inside(r["day"]) is None]
    order_of = {r["id"]: order_report._order_id(r["note"]) for r in rows if r["source"] == "order"}
    labels = _labels(conn, data, [o for o in order_of.values() if o], label_cache)
    cards = _cards(conn, [o for o in order_of.values() if o])
    catalog = _catalog(conn, [r["goods_id"] for r in rows])
    from . import connections
    acc_labels: Dict[int, str] = {}
    for r in rows:
        oid = order_of.get(r["id"])
        if oid:
            account = labels.get(oid, "") or "без аккаунта"
        else:
            if r["account_id"] is not None and r["account_id"] not in acc_labels:
                acc_labels[r["account_id"]] = connections.get_sheet_label(conn, r["account_id"])
            account = finance_split.account_of(data, acc_labels.get(r["account_id"], "") if r["account_id"] is not None else "")
        card = cards.get(oid, {}) if oid else {}
        cat = catalog.get(str(r["goods_id"]), {})
        size = size_of(r["name"]) if size_of(r["name"]) != NONE else cat.get("size", NONE)
        out_sales.append({"day": r["day"], "account": account, "manager": (card.get("responsible") if oid else r["author"]) or NO_MANAGER,
                          "point": r["point"] or NONE, "brand": cat.get("brand") or _brand(r["brand_key"]),
                          "model": cat.get("model") or r["name"] or NONE, "size": size,
                          "diameter": str(r["diameter"]) if r["diameter"] else NONE, "season": SEASON_NAMES.get(r["season"], NONE),
                          "order": "o%d" % oid if oid else "s%d" % r["id"], "pieces": int(r["pieces"]), "revenue": float(r["sale_total"]),
                          "profit": float(r["margin_total"])})
    # the tyres the points are paid for (as «Раздел прибыли»: order_report.build, one issue a chain, refused ones too)
    report = order_report.build(conn, start, end)
    pay_orders = [e.get("order") for entries in report["payouts"].values() for e in entries if e.get("issue_pieces")]
    labels = _labels(conn, data, [o for o in pay_orders if o], label_cache)
    for entries in report["payouts"].values():
        for e in entries:
            if e.get("issue_pieces") and inside(e["day"]) is None:
                account = labels.get(e.get("order"), "") if e.get("order") else ""
                key = (e["day"], account or "без аккаунта")
                pay[key] = pay.get(key, 0) + int(e["issue_pieces"])
    # «Невыкуп» and «Отмена» of the panel: the orders that entered «Отмена» / «На ОТХ» on these days
    lost = conn.execute("SELECT c.id, c.entered_at, c.cancel_reason, c.deal_kind, c.responsible, p.name, s.code FROM order_card c "
                        "JOIN order_stage s ON s.id = c.stage_id LEFT JOIN point p ON p.id = c.point_id "
                        "WHERE s.code IN ('cancel', 'oth') AND substr(c.entered_at, 1, 10) BETWEEN ? AND ?", (start, end)).fetchall()
    lost = [r for r in lost if inside(r[1][:10]) is None]
    labels = _labels(conn, data, [r[0] for r in lost], label_cache)
    items: Dict[int, List[tuple]] = {}
    ids = [r[0] for r in lost]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for row in conn.execute("SELECT order_id, goods_id, name, brand_key, season, diameter, qty, sale_unit FROM order_item "
                                "WHERE order_id IN (%s)" % ",".join("?" * len(part)), part):
            items.setdefault(row[0], []).append(row[1:])
    catalog = _catalog(conn, [it[0] for found in items.values() for it in found])
    for oid, entered, reason, deal_kind, resp, point, code in lost:
        mark = order_sheet.realization({"id": oid, "stage": {"code": code}, "deal_kind": deal_kind, "cancel_reason": reason}, conn)
        if mark not in (order_sheet.NOT_BOUGHT, order_sheet.CANCELLED):
            continue
        for goods, name, brand_key, season, diameter, qty, unit in items.get(oid, []):
            cat = catalog.get(str(goods), {})
            size = size_of(name) if size_of(name) != NONE else cat.get("size", NONE)
            out_losses.append({"day": entered[:10], "account": labels.get(oid, "") or "без аккаунта", "manager": resp or NO_MANAGER,
                               "point": point or NONE, "brand": cat.get("brand") or _brand(brand_key), "model": cat.get("model") or name or NONE,
                               "size": size, "diameter": str(diameter) if diameter else NONE, "season": SEASON_NAMES.get(season, NONE),
                               "order": "o%d" % oid, "kind": "refuse" if mark == order_sheet.NOT_BOUGHT else "cancel",
                               "pieces": int(qty or 0), "amount": round(float(qty or 0) * float(unit or 0), 2)})
    # the expenses and the corrections, as finance_split.compute takes them
    expenses = []
    for e in finance_split.period_expenses(conn, start, end, inside, report)["rows"]:     # the points' accrual too, by itself
        kind, label = finance_split.target(e, data)
        expenses.append({"day": e["day"], "article": e["article"], "amount": float(e["amount"]), "kind": kind,
                         "account": finance_split.account_of(data, label) if kind == "account" else ""})
    adjusts = [{"day": a["day"], "account": finance_split.account_of(data, a["account"]), "amount": float(a["amount"])}
               for a in finance_split.list_adjusts(conn, start, end)]
    return {"sales": out_sales, "losses": out_losses, "expenses": expenses, "adjusts": adjusts, "pay": pay, "file_sold": file_sold,
            "report": report, "span": (start, end),
            "accounts": [a["label"] for a in data["accounts"] if not a.get("hidden")], "imported": [(b["start"], b["end"]) for b in batches]}


def avito_spend(conn, start: str, end: str) -> Dict[str, float]:
    """Account of «Раздел прибыли» → what Avito took on these days («Аналитика рекламы», ad_spend_day)."""
    from . import ads_spend, connections
    data = finance_split.settings(conn)
    out: Dict[str, float] = {}
    for account_id, spend in conn.execute("SELECT account_id, SUM(spend) FROM ad_spend_day WHERE day BETWEEN ? AND ? AND avito_id != ? "
                                          "GROUP BY account_id", (start, end, ads_spend.MARK)):
        if not spend:
            continue
        label = connections.get_sheet_label(conn, account_id)
        if not label:
            found = conn.execute("SELECT name FROM account WHERE id = ?", (account_id,)).fetchone()
            label = found[0] if found else "аккаунт №%d" % account_id
        key = finance_split.account_of(data, label)
        out[key] = out.get(key, 0.0) + float(spend)
    return out


# ---- the count of a part of the facts -----------------------------------------------------------------------------------------------------

def _within(rows: Iterable[dict], start: str, end: str) -> List[dict]:
    return [r for r in rows if start <= r["day"] <= end]


def matches(row: dict, chosen: Dict[str, str]) -> bool:
    return all(row.get(k) == v for k, v in chosen.items() if v)


def sold_by_account(f: dict, start: str, end: str) -> Dict[str, int]:
    """account → the tyres sold the expenses are shared by, as finance_split.compute counts them: the panel's sales, and on the days of an
    import «продано, шт» of every row of the file (an account with refusals only is there too, with 0)."""
    sold: Dict[str, int] = {}
    for r in _within(f["sales"], start, end):
        if not r.get("file"):
            sold[r["account"]] = sold.get(r["account"], 0) + r["pieces"]
    for (day, account), n in f.get("file_sold", {}).items():
        if start <= day <= end:
            sold[account] = sold.get(account, 0) + n
    return sold


def account_expenses(f: dict, start: str, end: str) -> Dict[str, float]:
    """account → its expenses of the days (own + the points' by the paid tyres + the common by the tyres sold) − its corrections, the very
    rule of finance_split.compute."""
    expenses = _within(f["expenses"], start, end)
    sold = sold_by_account(f, start, end)
    pay: Dict[str, int] = {}
    for (day, account), n in f["pay"].items():
        if start <= day <= end:
            pay[account] = pay.get(account, 0) + n
    accounts = list(dict.fromkeys(list(f["accounts"]) + list(sold) + list(pay) + [e["account"] for e in expenses if e["kind"] == "account"]
                                  + [a["account"] for a in _within(f["adjusts"], start, end)]))
    out = {a: 0.0 for a in accounts}
    points = common = 0.0
    for e in expenses:
        if e["kind"] == "account":
            out[e["account"]] += e["amount"]
        elif e["kind"] == finance_split.SPLIT_POINTS:
            points += e["amount"]
        else:
            common += e["amount"]
    sold_all, pay_all = sum(sold.values()), sum(pay.values())
    for a in accounts:
        if pay_all:
            out[a] += points * pay.get(a, 0) / pay_all
        else:
            out[a] += finance_split._ratio(points, sold.get(a, 0), sold_all, len(accounts))
        out[a] += finance_split._ratio(common, sold.get(a, 0), sold_all, len(accounts))
    for adj in _within(f["adjusts"], start, end):
        out[adj["account"]] -= adj["amount"]
    return out


def _pct(part, whole) -> Optional[float]:
    return round(100.0 * part / whole, 1) if whole else None


def _div(part, whole) -> Optional[float]:
    return round(part / whole, 2) if whole else None


def summary(f: dict, start: str, end: str, chosen: Optional[Dict[str, str]] = None, avito: Optional[Dict[str, float]] = None,
            point_fees: Optional[float] = None, point_pieces: Optional[int] = None) -> dict:
    """The main figures of the days start..end for the rows that fit `chosen` (the slices)."""
    chosen = {k: v for k, v in (chosen or {}).items() if v}
    all_sales = _within(f["sales"], start, end)
    sales = [r for r in all_sales if matches(r, chosen)]
    losses = [r for r in _within(f["losses"], start, end) if matches(r, chosen)]
    by_account = account_expenses(f, start, end)
    if not chosen:
        expenses = sum(by_account.values())
    elif set(chosen) == {"account"}:
        expenses = by_account.get(chosen["account"], 0.0)
    else:                                            # a part of an account carries its share of the account's tyres sold
        sold = sold_by_account(f, start, end)
        mine: Dict[str, int] = {}
        for r in sales:
            mine[r["account"]] = mine.get(r["account"], 0) + r["pieces"]
        expenses = sum(by_account.get(a, 0.0) * n / sold[a] for a, n in mine.items() if sold.get(a))
    revenue = round(sum(r["revenue"] for r in sales), 2)
    profit = round(sum(r["profit"] for r in sales), 2)
    expenses = round(expenses, 2)
    net = round(profit - expenses, 2)
    pieces = sum(r["pieces"] for r in sales)
    orders = len({r["order"] for r in sales})
    refuse = [r for r in losses if r["kind"] == "refuse"]
    cancel = [r for r in losses if r["kind"] == "cancel"]
    refuse_pcs, cancel_pcs = sum(r["pieces"] for r in refuse), sum(r["pieces"] for r in cancel)
    # the shares of «невыкуп» / «отмена» only when something was sold (2026-12-02: with 0 sold «невыкуп 62,7 %» meant nothing): «—»
    base = pieces + refuse_pcs + cancel_pcs if pieces else 0
    out = {"revenue": revenue, "profit": profit, "expenses": expenses, "net": net, "margin": _pct(profit, revenue),
           "net_margin": _pct(net, revenue), "expense_share": _pct(expenses, profit) if profit > 0 else None,
           "pieces": pieces, "per_day": round(pieces / days_of(start, end), 2), "avg_price": _div(revenue, pieces),
           "profit_per_tyre": _div(profit, pieces), "net_per_tyre": _div(net, pieces), "avg_order": _div(revenue, orders), "orders": orders,
           "refuse_pieces": refuse_pcs, "refuse_sum": round(sum(r["amount"] for r in refuse), 2), "refuse_pct": _pct(refuse_pcs, base),
           "cancel_pieces": cancel_pcs, "cancel_sum": round(sum(r["amount"] for r in cancel), 2), "cancel_pct": _pct(cancel_pcs, base),
           "loss_pct": _pct(refuse_pcs + cancel_pcs, base)}
    if avito is not None:
        if chosen.get("account"):
            spend = avito.get(chosen["account"], 0.0)
        elif chosen:
            spend = None                             # Avito takes money by account, not by brand or size
        else:
            spend = sum(avito.values())
        out["avito"] = round(spend, 2) if spend is not None else None
        out["avito_per_tyre"] = _div(spend, pieces) if spend is not None else None
    if point_fees is not None:
        out["point_fees"] = round(point_fees, 2)
        out["point_per_tyre"] = _div(point_fees, point_pieces if point_pieces is not None else pieces)
    return out


# the cards of the page: (key, name, kind: money / pct / count / num, «больше — лучше»)
CARDS = (("revenue", "Оборот", "money", True), ("profit", "Наценка", "money", True),
         ("terms", "Бонус + ЕЖ", "money", True),           # «Условия расчёта» (the owner 2026-12-01): only when the page adds it
         ("expenses", "Расходы", "money", False),
         ("net", "Чистая прибыль", "money", True), ("margin", "Маржинальность", "pct", True), ("net_margin", "Чистая рентабельность", "pct", True),
         ("expense_share", "Доля расходов в наценке", "pct", False), ("pieces", "Шин продано", "count", True), ("per_day", "Шин в день", "num", True),
         ("avg_price", "Средняя цена шины", "money", True), ("profit_per_tyre", "Наценка на шину", "money", True),
         ("net_per_tyre", "Чистая прибыль на шину", "money", True), ("avg_order", "Средний заказ", "money", True),
         ("refuse_pieces", "Невыкуп, шт", "count", False), ("refuse_sum", "Невыкуп, ₽", "money", False), ("refuse_pct", "Невыкуп, %", "pct", False),
         ("cancel_pieces", "Отмена, шт", "count", False), ("cancel_sum", "Отмена, ₽", "money", False), ("cancel_pct", "Отмена, %", "pct", False),
         ("avito_per_tyre", "Авито на 1 проданную шину", "money", False), ("point_per_tyre", "Выплаты точкам на шину", "money", False))


def compare(now: dict, before: dict) -> List[dict]:
    """The cards: the value, the one before, the change (in % of money and counts, in п.п. of shares) and whether it is good."""
    return [change(key, name, kind, up_good, now.get(key), before.get(key)) for key, name, kind, up_good in CARDS if key in now]


def change(key: str, name: str, kind: str, up_good: Optional[bool], value, old) -> dict:
    """One card of `compare`: the change in % of money and counts, in п.п. of shares; `up_good` None — neither good nor bad."""
    delta, rel = None, None
    if value is not None and old is not None:
        delta = round(value - old, 2)
        if kind != "pct" and old:
            rel = round(100.0 * delta / abs(old), 1)
    good = None if not delta or up_good is None else (delta > 0) == up_good
    return {"key": key, "name": name, "kind": kind, "value": value, "before": old, "delta": delta, "rel": rel, "good": good}


def _monday(day: str) -> date:
    d = date.fromisoformat(day)
    return d - timedelta(days=d.weekday())


def weeks(f: dict, start: str, end: str, chosen: Dict[str, str]) -> List[dict]:
    """The weeks (Monday to Sunday) of the chart: those of the period, at least WEEKS_MIN up to the end; the last one may be not whole."""
    last = _monday(end)
    first = min(_monday(start), last - timedelta(weeks=WEEKS_MIN - 1))
    out = []
    while first <= last:
        a, b = first.isoformat(), min(first + timedelta(days=6), date.fromisoformat(end)).isoformat()
        got = summary(f, a, b, chosen)
        out.append({"start": a, "end": b, "revenue": got["revenue"], "net": got["net"], "pieces": got["pieces"], "profit": got["profit"],
                    "orders": got["orders"], "avg_order": got["avg_order"], "loss_pct": got["loss_pct"]})
        first += timedelta(weeks=1)
    top = max([abs(w["revenue"]) for w in out] + [abs(w["net"]) for w in out] + [1.0])
    for w in out:
        w["revenue_h"], w["net_h"] = round(100.0 * max(w["revenue"], 0) / top, 1), round(100.0 * abs(w["net"]) / top, 1)
    return out


def group(rows: List[dict], key: str, limit: int = 0) -> List[dict]:
    got: Dict[str, dict] = {}
    for r in rows:
        line = got.setdefault(r[key], {"name": r[key], "pieces": 0, "revenue": 0.0, "profit": 0.0, "orders": set()})
        line["pieces"] += r["pieces"]
        line["revenue"] += r["revenue"]
        line["profit"] += r["profit"]
        line["orders"].add(r["order"])
    out = sorted(got.values(), key=lambda x: (-x["pieces"], -x["revenue"], x["name"]))
    for line in out:
        line["orders"] = len(line["orders"])
        line["revenue"], line["profit"] = round(line["revenue"], 2), round(line["profit"], 2)
        line["profit_per_tyre"] = _div(line["profit"], line["pieces"])
    return out[:limit] if limit else out


def point_lines(f: dict, start: str, end: str, chosen: Dict[str, str]) -> List[dict]:
    sales = [r for r in _within(f["sales"], start, end) if matches(r, chosen)]
    losses = [r for r in _within(f["losses"], start, end) if matches(r, chosen)]
    got = {line["name"]: dict(line, refused=0, cancelled=0) for line in group(sales, "point")}
    for r in losses:
        line = got.setdefault(r["point"], {"name": r["point"], "pieces": 0, "revenue": 0.0, "profit": 0.0, "orders": 0, "profit_per_tyre": None,
                                           "refused": 0, "cancelled": 0})
        line["refused" if r["kind"] == "refuse" else "cancelled"] += r["pieces"]
    for line in got.values():
        line["refuse_pct"] = _pct(line["refused"], line["pieces"] + line["refused"] + line["cancelled"]) if line["pieces"] else None  # 0 sold: «—»
    return sorted(got.values(), key=lambda x: (-x["pieces"], x["name"]))


def account_lines(f: dict, start: str, end: str, chosen: Dict[str, str], avito: Dict[str, float]) -> List[dict]:
    sales = [r for r in _within(f["sales"], start, end) if matches(r, chosen)]
    expenses = account_expenses(f, start, end)
    sold_all = sold_by_account(f, start, end)
    out = []
    for line in group(sales, "account"):
        whole = sold_all.get(line["name"], 0)
        by_account_only = not {k for k in chosen if chosen[k]} - {"account"}
        if by_account_only:                              # the whole account: its expenses as «Раздел прибыли» has them
            exp = expenses.get(line["name"], 0.0)
        else:
            exp = expenses.get(line["name"], 0.0) * line["pieces"] / whole if whole else 0.0
        spend = avito.get(line["name"]) if by_account_only else None
        out.append(dict(line, expenses=round(exp, 2), net=round(line["profit"] - exp, 2), net_per_tyre=_div(line["profit"] - exp, line["pieces"]),
                        avito=round(spend, 2) if spend is not None else None,
                        avito_per_tyre=_div(spend, line["pieces"]) if spend is not None else None))
    return out


def options(f: dict) -> Dict[str, List[str]]:
    """The values each slice can take (those met in the data of the page)."""
    out: Dict[str, set] = {k: set() for k in SLICES}
    for r in f["sales"] + f["losses"]:
        for k in SLICES:
            if r.get(k) and r[k] != NONE:
                out[k].add(r[k])
    return {k: sorted(v, key=lambda x: (len(x) if k == "diameter" else 0, x.casefold())) for k, v in out.items()}


def feed_sizes(conn) -> Optional[set]:
    """The sizes the feed holds now (published_state × the supplier's cards); None — no feed is known (the signal is not counted)."""
    goods = [r[0] for r in conn.execute("SELECT DISTINCT goods_id FROM published_state")]
    if not goods:
        return None
    return {c["size"] for c in _catalog(conn, goods).values() if c["size"] != NONE}


def avito_with_expenses(f: dict, start: str, end: str, avito: Dict[str, float]) -> Dict[str, float]:
    """Avito of the accounts: the readings of Avito; an account without any — the expenses «Авито…» of «Расходы» that lie on it."""
    out = dict(avito)
    for e in _within(f["expenses"], start, end):
        if e["kind"] == "account" and AVITO_ARTICLE.match(e["article"]) and e["account"] not in avito:
            out[e["account"]] = out.get(e["account"], 0.0) + e["amount"]
    return out


# ---- the signals «Точки роста и просадки» ----------------------------------------------------------------------------------------------

def _money(value) -> str:
    return finance._money(value)


def signals(conn, f: dict, start: str, end: str, avito_now: Dict[str, float], avito_before: Dict[str, float],
            settings: Optional[dict] = None, sizes_in_feed: Optional[set] = None) -> List[dict]:
    """[{"key", "level" (warn / info), "title", "text", "advice"}]: only what to look at, never a change of a price, the feed or Avito.
    The week: the 7 days up to the end of the period against the 7 before; the rest: the period against the one before (`f` must hold both)."""
    s = settings or dict(DEFAULTS)
    out = []
    # 1. the sales of the week fell
    w_start = (date.fromisoformat(end) - timedelta(days=6)).isoformat()
    p_start, p_end = previous(w_start, end)
    week, last = _within(f["sales"], w_start, end), _within(f["sales"], p_start, p_end)
    now_rev, old_rev = sum(r["revenue"] for r in week), sum(r["revenue"] for r in last)
    if old_rev > 0 and now_rev < old_rev * (1 - s["drop_pct"] / 100.0):
        fell = []
        for key, name in (("account", "аккаунт"), ("brand", "бренд")):
            a = {g["name"]: g["revenue"] for g in group(week, key)}
            b = {g["name"]: g["revenue"] for g in group(last, key)}
            drops = sorted(((b[k] - a.get(k, 0.0), k) for k in b if a.get(k, 0.0) < b[k]), reverse=True)[:3]
            fell += ["%s «%s» −%s" % (name, k, _money(d)) for d, k in drops]
        out.append({"key": "drop", "level": "warn", "title": "Продажи недели упали на %s %%" % _num(round(100 * (1 - now_rev / old_rev), 1)),
                    "text": "Оборот %s против %s неделей раньше. Просели: %s." % (_money(now_rev), _money(old_rev), "; ".join(fell) or "—"),
                    "advice": "Проверьте объявления и цены просевших аккаунтов и брендов, наличие ходовых позиций."})
    # 2. the refusals of a point above the average
    lines = [l for l in point_lines(f, start, end, {}) if l["name"] != NONE]
    total = sum(l["pieces"] + l["refused"] + l["cancelled"] for l in lines)
    avg = _pct(sum(l["refused"] for l in lines), total) if any(l["pieces"] for l in lines) else None   # nothing sold: no share, no signal
    if avg is not None:
        for l in lines:
            seen = l["pieces"] + l["refused"] + l["cancelled"]
            if seen >= s["min_point_tyres"] and l["refuse_pct"] is not None and l["refuse_pct"] > avg + s["refuse_pp"]:
                out.append({"key": "refuse:" + l["name"], "level": "warn", "title": "Точка «%s»: невыкуп %s %%" % (l["name"], _num(l["refuse_pct"])),
                            "text": "В среднем по точкам %s %%, у точки выше на %s п.п. (%d шин из %d)." % (
                                _num(avg), _num(round(l["refuse_pct"] - avg, 1)), l["refused"], seen),
                            "advice": "Проверьте звонки клиентам и напоминания точки о приезде шин."})
    # 3. Avito per tyre of an account grew
    pb_start, pb_end = previous(start, end)
    sold_now = {g["name"]: g["pieces"] for g in group(_within(f["sales"], start, end), "account")}
    sold_old = {g["name"]: g["pieces"] for g in group(_within(f["sales"], pb_start, pb_end), "account")}
    for account in sorted(set(avito_now) & set(avito_before)):
        a, b = _div(avito_now[account], sold_now.get(account, 0)), _div(avito_before[account], sold_old.get(account, 0))
        if a is not None and b and a > b * (1 + s["avito_growth_pct"] / 100.0):
            out.append({"key": "avito:" + account, "level": "warn", "title": "Аккаунт «%s»: Авито на шину +%s %%" % (account, _num(round(100 * (a / b - 1), 1))),
                        "text": "%s на шину против %s в прошлом периоде." % (_money(a), _money(b)),
                        "advice": "Пересмотрите объявления и бюджет аккаунта: что тратит и не продаёт."})
    # 4–5. the hot sizes: a low margin, none in the feed
    sales = _within(f["sales"], start, end)
    sizes = [g for g in group(sales, "size") if g["name"] != NONE][:int(s["hot_sizes"])]
    pieces = sum(r["pieces"] for r in sales)
    avg_tyre = _div(sum(r["profit"] for r in sales), pieces)
    if avg_tyre and avg_tyre > 0:
        low = [g for g in sizes if g["profit_per_tyre"] is not None and g["profit_per_tyre"] < avg_tyre * (1 - s["low_margin_pct"] / 100.0)]
        if low:
            out.append({"key": "low_margin", "level": "info", "title": "Ходовые размеры с низкой наценкой",
                        "text": "; ".join("%s — %s на шину (%d шт.)" % (g["name"], _money(g["profit_per_tyre"]), g["pieces"]) for g in low)
                        + ". В среднем %s на шину." % _money(avg_tyre),
                        "advice": "Поднимите цену на эти размеры: спрос есть."})
    if sizes_in_feed is not None:
        gone = [g for g in sizes if g["name"] not in sizes_in_feed]
        if gone:
            out.append({"key": "no_stock", "level": "info", "title": "Ходовые размеры без остатков в фиде",
                        "text": "; ".join("%s (%d шт. продано)" % (g["name"], g["pieces"]) for g in gone) + ".",
                        "advice": "Добавьте эти размеры в фид: найдите позиции у поставщика."})
    # 6. one brand holds too much
    if pieces:
        for g in group(sales, "brand"):
            share = _pct(g["pieces"], pieces)
            if g["name"] != NONE and share is not None and share > s["brand_share_pct"]:
                out.append({"key": "brand:" + g["name"], "level": "info", "title": "Бренд «%s» — %s %% продаж" % (g["name"], _num(share)),
                            "text": "%d шин из %d за период." % (g["pieces"], pieces),
                            "advice": "Риск зависимости от поставщика: добавьте другие бренды тех же размеров."})
    return out


def terms_signal(conn, today: str) -> List[dict]:
    """The one line «Позиции без условий поставщика» of the Dashboard (calc_terms.without_terms: sold in 30 days or in the feed now, no
    term today — their bonus and ЕЖ are not counted); [] when there are none. No threshold of its own; not in «Отчёт за период»."""
    from . import calc_terms
    missing = calc_terms.without_terms(conn, today)
    if not missing:
        return []
    brands = ", ".join("«%s»" % m["label"] for m in missing[:5]) + (" и ещё %d" % (len(missing) - 5) if len(missing) > 5 else "")
    return [{"key": "no_terms", "level": "info", "title": "Позиции без условий поставщика: %d %s" % (len(missing), _brands_word(len(missing))),
             "text": "%s — продано %d шин за %d дней, в фиде %d позиций; бонус и ЕЖ по ним не считаются." % (
                 brands, sum(m["sold"] for m in missing), calc_terms.MISSING_DAYS, sum(m["feed"] for m in missing)),
             "advice": "Задайте условия в «Настройки → Условия расчёта».", "href": "/settings/calc-terms#calc-terms-missing",
             "link": "Задать условия"}]


def _brands_word(n: int) -> str:
    return "бренд" if n % 10 == 1 and n % 100 != 11 else "бренда" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "брендов"


# ---- the page --------------------------------------------------------------------------------------------------------------------------------

def _point_fees(conn, start: str, end: str, point: str = "", f: Optional[dict] = None, shift: Optional[Dict[str, float]] = None) -> Tuple[float, int]:
    """What the points are owed for the days by the rule of their income (order_report.build) and the tyres of that report (the report of
    `facts` again when it is of the same days and no point is chosen). The days of a closed period — as they were closed, what was accrued
    since — on the day of its correction (finance_split.points_shift, `shift`: counted already); all the days closed — the very sum of
    their closed count. Open days may differ from «Начислено точкам»: an order sold in parts in two periods is shared here by the tyres of
    each, the ledger keeps it whole on the day of its first sale. One point: by the ledger of today, the saved count knows no points."""
    from . import order_report
    point = point if point and point != NONE else ""
    if f is not None and not point and f.get("span") == (start, end):
        report = f["report"]
    else:
        report = order_report.build(conn, start, end, point=point)
    if point:
        return report["total"]["fee"], report["total"]["pieces"]
    closed = finance_split.points_as_closed(conn, start, end)
    if closed is not None:
        return closed, report["total"]["pieces"]
    shift = finance_split.points_shift(conn, start, end) if shift is None else shift
    return round(report["total"]["fee"] + sum(v for day, v in shift.items() if start <= day <= end), 2), report["total"]["pieces"]


def dashboard(conn, kind: str, today: str, start: str = "", end: str = "", chosen: Optional[Dict[str, str]] = None,
              visual: bool = False, compare_to: str = "prev") -> dict:
    """The page's figures; `visual` — the data of its charts as well (finance_dash_charts.build: the same figures arranged, no formula
    of their own). `compare_to` (COMPARE): the cards against the period right before, the same days a month back, or nothing."""
    kind, start, end = period(kind, today, start, end)
    chosen = {k: str(v) for k, v in (chosen or {}).items() if k in SLICES and v}
    compare_to = compare_mode(compare_to)
    pb_start, pb_end = previous(start, end)
    p_start, p_end = month_back(start, end) if compare_to == "month" else (pb_start, pb_end)
    w_first = min(_monday(start), _monday(end) - timedelta(weeks=WEEKS_MIN - 1)).isoformat()
    week_before = (date.fromisoformat(end) - timedelta(days=13)).isoformat()
    f = facts(conn, min(p_start, pb_start, w_first, week_before), end)
    avito_now = avito_with_expenses(f, start, end, avito_spend(conn, start, end))
    avito_old = avito_with_expenses(f, p_start, p_end, avito_spend(conn, p_start, p_end))
    # the signals always weigh the period right before (signals: «Авито на шину» against the tyres of previous()), whatever the cards compare
    avito_sig = avito_old if (p_start, p_end) == (pb_start, pb_end) else avito_with_expenses(f, pb_start, pb_end, avito_spend(conn, pb_start, pb_end))
    point = chosen.get("point", "") if set(chosen) <= {"point"} else None
    shift = finance_split.points_shift(conn, min(p_start, start), end) if point == "" else {}
    fees_now = _point_fees(conn, start, end, point, shift=shift) if point is not None else (None, None)
    fees_old = _point_fees(conn, p_start, p_end, point, shift=shift) if point is not None else (None, None)
    now = summary(f, start, end, chosen, avito_now, *fees_now)
    before = summary(f, p_start, p_end, chosen, avito_old, *fees_old)
    terms, terms_accounts = None, {}
    if set(chosen) <= {"account"}:                   # the terms are a line of a whole order: a brand, a size or a point is not one
        total, terms_accounts = terms_by_account(conn, start, end)
        old_total, old_accounts = terms_by_account(conn, p_start, p_end)
        account = chosen.get("account")
        terms = terms_accounts.get(account) if account else total
        old_terms = old_accounts.get(account) if account else old_total
        now["terms"] = terms["margin"] if terms else None              # a figure of its own: «наценка» and the net stay as they are
        before["terms"] = old_terms["margin"] if old_terms else None
    sales = [r for r in _within(f["sales"], start, end) if matches(r, chosen)]
    settings = signal_settings(conn)
    out = {"kind": kind, "start": start, "end": end, "prev_start": p_start, "prev_end": p_end, "chosen": chosen, "now": now,
           "before": before, "cards": compare(now, before if compare_to != "none" else {}), "compare": compare_to, "weeks": weeks(f, start, end, chosen), "models": group(sales, "model", TOP),
           "sizes": group([r for r in sales if r["size"] != NONE], "size", TOP), "points": point_lines(f, start, end, chosen),
           "accounts": account_lines(f, start, end, chosen, avito_now), "options": options(f), "settings": settings,
           "signals": signals(conn, f, start, end, avito_now, avito_sig, settings, feed_sizes(conn)) + terms_signal(conn, today),
           "imported": f["imported"], "fees_hidden": point is None, "terms": terms, "terms_accounts": terms_accounts}
    out["plan"] = plan_progress(conn, f, min(p_start, pb_start, w_first, week_before), end, today) if not chosen else None
    if visual:
        from . import finance_dash_charts
        out["charts"] = finance_dash_charts.build(conn, f, out, today)
        out["points_apart"] = finance_split.points_apart(conn, start, end, shift)
    return out


def plan_progress(conn, f: dict, loaded: str, end: str, today: str) -> Optional[dict]:
    """The plan of the month of the period's end against its fact (finance_dash_plan.progress; the owner 2026-12-08): the fact is
    `summary` of the days of the month up to today — the figures of the cards for those days; the days `f` does not hold are read anew."""
    from . import finance_dash_plan

    def fact_of(a: str, b: str) -> dict:
        return summary(f if loaded <= a and b <= end else facts(conn, a, b), a, b)
    return finance_dash_plan.progress(conn, end[:7], today, fact_of)


def brief(conn, start: str, end: str) -> dict:
    """The few figures of finance the other pages of «Аналитика» show (the owner and the partner): the expenses, the net profit, per tyre;
    Avito per tyre by account; the points' fees per tyre."""
    f = facts(conn, start, end)
    avito = avito_with_expenses(f, start, end, avito_spend(conn, start, end))
    fee, fee_pieces = _point_fees(conn, start, end, "", f)
    got = summary(f, start, end, None, avito, fee, fee_pieces)
    got["accounts"] = {l["name"]: l for l in account_lines(f, start, end, {}, avito)}
    got["start"], got["end"] = start, end
    got["imported"] = bool(f["imported"])
    return got


def _terms_of_orders(conn, start: str, end: str) -> List[Tuple[int, dict]]:
    """(order, its line by «Условия расчёта») of the orders whose first sale (not reversed) is on these days: calc_terms.order_margin on
    calc_terms.order_day — the very line of the order's card (calc_terms.for_card); an order without a single position that has a term is
    left out. One order, one period: an order sold in parts on two weeks counts once, on the week of its first sale, so the weeks of a
    month sum to the month (no double count)."""
    from . import calc_terms, order_report
    from . import import_link                       # counted by the checked import already (2026-12-24): not a second time
    rows = [{"note": note, "day": day, "name": name, "source": "order"} for note, day, name in conn.execute(
        "SELECT note, day, name FROM sale WHERE source = 'order' AND reversed_at IS NULL AND day <= ?", (end,))]
    first: Dict[int, str] = {}
    for r in import_link.drop_sales(conn, rows):    # by the order's size, as the sales of `facts` ({order: {size: day}})
        oid, day = order_report._order_id(r["note"]), r["day"]
        if oid is not None and (oid not in first or day < first[oid]):
            first[oid] = day
    ids = sorted(oid for oid, day in first.items() if start <= day <= end)
    terms, pricing = calc_terms.list_terms(conn), calc_terms.pricing_of(conn)       # bonus or discount brand: calc_terms.counted
    out: List[Tuple[int, dict]] = []
    names = ("id", "webmim_id", "webmim_number", "created_at")
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        cards = {r[0]: dict(zip(names, r)) for r in conn.execute("SELECT %s FROM order_card WHERE id IN (%s)" % (", ".join(names), ",".join("?" * len(part))), part)}
        items: Dict[int, List[dict]] = {}
        cols = ("brand_key", "season", "diameter", "qty", "supplier_price", "goods_id", "purchase_manual", "sale_mark")   # the sale and «Распродажа» too
        for row in conn.execute("SELECT order_id, %s FROM order_item WHERE order_id IN (%s)" % (", ".join(cols), ",".join("?" * len(part))), part):
            items.setdefault(row[0], []).append(dict(zip(cols, row[1:])))
        for oid, card in sorted(cards.items()):
            got = calc_terms.order_margin(items.get(oid, []), terms, calc_terms.order_day(conn, card), pricing)
            if got is not None:
                out.append((oid, got))
    return out


def _terms_sum(lines: Iterable[Tuple[int, dict]]) -> Optional[dict]:
    margin, counted, missing = 0.0, 0, 0
    for _oid, got in lines:
        margin += got["margin"]
        counted += 1
        missing += 1 if got["missing"] else 0
    return {"margin": round(margin, 2), "orders": counted, "missing": missing} if counted else None


def orders_terms(conn, start: str, end: str) -> Optional[dict]:
    """«Доходность по «Условиям расчёта»» of the orders sold on these days (the order's line, calc_terms.for_card, summed):
    {"margin", "orders", "missing" (orders with a position without a term)}; None — not a single order with a term.
    A figure of its own (the owner 2026-12-01): never added to «наценка», the net profit nor «Раздел прибыли»."""
    return _terms_sum(_terms_of_orders(conn, start, end))


def terms_by_account(conn, start: str, end: str) -> Tuple[Optional[dict], Dict[str, dict]]:
    """orders_terms of the days and the same by the account of «Раздел прибыли» (as the sales of `facts`: «без аккаунта» when none)."""
    lines = _terms_of_orders(conn, start, end)
    labels = _labels(conn, finance_split.settings(conn), [oid for oid, _ in lines], {})
    by: Dict[str, List[Tuple[int, dict]]] = {}
    for oid, got in lines:
        by.setdefault(labels.get(oid, "") or "без аккаунта", []).append((oid, got))
    return _terms_sum(lines), {label: _terms_sum(part) for label, part in by.items()}
