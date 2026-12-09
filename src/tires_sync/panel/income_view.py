"""The data of «Доход» of a point (ТЗ 80, 91, 92, 95; routes_mypoint.mypoint_income): the tabs «Доход», «Бонусы», «KPI» and the active debt
on top. Only what the point is paid (order_report.build through point_payouts): the rates and the sums, the point's own orders and clients;
nothing of the purchase, the profit or the prices."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Dict, List

from .. import order_report, point_payouts

TABS = {"income": "Доход", "bonus": "Бонусы", "kpi": "KPI"}
PAY = {"active": "Не рассчитан", "paid": "Рассчитан", "all": "Все"}
DEALS = {"all": "Все", "done": "Выполненные", "work": "В работе", "lost": "Не состоялось"}
SORTS = {"date": "по дате", "sum": "по сумме"}


def rub(value) -> str:
    text = "{:,.2f}".format(round(float(value or 0), 2)).replace(",", " ").replace(".00", "").replace(".", ",")
    return text + " ₽"


MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")


def long_day(day: str) -> str:
    """«2026-12-01» → «01 декабря 2026 года» (the texts of «KPI»)."""
    found = date.fromisoformat(day[:10])
    return "%02d %s %d года" % (found.day, MONTHS[found.month - 1], found.year)


def _day(text, default: str) -> str:
    try:
        return date.fromisoformat(str(text or "").strip()[:10]).isoformat()
    except ValueError:
        return default


def _month_bounds(month: str):
    first = date.fromisoformat(month + "-01")
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return first.isoformat(), last.isoformat()


def _filters(args, today: str, default_from: str = point_payouts.LEDGER_FROM) -> dict:
    tab = args.get("tab", "") if args.get("tab", "") in TABS else "income"
    month = str(args.get("m", "")).strip()[:7]
    try:                                                    # «Месяц» of the first page (a link of before): its days
        start, end = _month_bounds(month)
    except ValueError:                                      # by default from the current period (after the office's closing)
        start, end = _day(args.get("from"), default_from), _day(args.get("to"), today)
    if start > end:
        start, end = end, start
    km = str(args.get("km", "")).strip()[:7]
    try:
        _month_bounds(km)
    except ValueError:
        km = today[:7]
    return {"tab": tab, "from": start, "to": end, "q": str(args.get("q", "")).strip()[:60],
            "pay": args.get("pay", "") if args.get("pay", "") in PAY else "active",
            "deal": args.get("deal", "") if args.get("deal", "") in DEALS else "all",
            "sort": args.get("sort", "") if args.get("sort", "") in SORTS else "date",
            "dir": "asc" if args.get("dir") == "asc" else "desc", "km": km}


def empty(args, today: str) -> dict:
    return {"f": _filters(args, today), "tabs": TABS, "pay_names": PAY, "deals": DEALS, "sorts": SORTS, "today": today, "rows": [],
            "income": {"orders": []}, "changes": ""}


# the owner 2026-11-27: «Изменения с ДД.ММ.ГГГГ» on each tab when its rates change on a day to come (the office's «Действует с» of
# «Настройки заказов → Расчёты», general or the point's own) or, on «Бонусы» and «KPI», on the start of the bonuses and KPI (BONUS_FROM);
# shown up to the end of the day after it, then gone. The count by the dates is order_report.rate_on / rate_for (the old rates before it)
TAB_RATES = {"income": ("point_fee",), "bonus": ("handoff_fee", "oth_sale_fee"), "kpi": ("kpi_orders", "kpi_tyres", "kpi_bonus")}


def changes_day(conn, point_id: int, tab: str, today: str) -> str:
    """The nearest day of a change of the rates of `tab` still to be said («ДД.ММ.ГГГГ»), else «»."""
    names = TAB_RATES.get(tab, ())
    days = {r["valid_from"] for r in order_report.list_rates(conn) if r["name"] in names}
    days |= {r["valid_from"] for r in order_report.list_point_rates(conn, point_id) if r["name"] in names}
    if tab in ("bonus", "kpi"):                                              # the start of the bonuses and KPI (the review of #96)
        days.add(order_report.BONUS_FROM)
    since = (date.fromisoformat(today[:10]) - timedelta(days=1)).isoformat()
    later = sorted(d for d in days if d >= since)
    return "%s.%s.%s" % (later[0][8:10], later[0][5:7], later[0][:4]) if later else ""


def _cards(conn, ids) -> Dict[int, dict]:
    """Order → its number, client, stage, positions (name × pieces) and wishes: three queries whatever the count. Never the comment of
    the order (the office's own notes) nor a price (review 2026-11-25)."""
    ids = sorted({int(i) for i in ids if i})
    out: Dict[int, dict] = {}
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        marks = ",".join("?" * len(part))
        for cid, number, name, phone, stage, kind, code in conn.execute(
                "SELECT c.id, c.webmim_number, c.client_name, c.client_phone, g.name, g.kind, g.code FROM order_card c "
                "JOIN order_stage g ON g.id = c.stage_id WHERE c.id IN (%s)" % marks, part):
            out[cid] = {"label": number or str(cid), "client": name, "phone": phone, "stage": stage, "kind": kind,
                        "code": code, "items": [], "wants": [], "pieces": 0}
        for oid, name, qty in conn.execute("SELECT order_id, name, qty FROM order_item WHERE order_id IN (%s) ORDER BY id" % marks, part):
            if oid in out:
                out[oid]["items"].append({"name": name, "qty": qty})
                out[oid]["pieces"] += qty
        for oid, brand, model, width, profile, radius, qty in conn.execute(
                "SELECT order_id, brand, model, width, profile, radius, qty FROM order_want WHERE order_id IN (%s) ORDER BY id" % marks, part):
            if oid in out:
                size = "%s/%s R%s" % (width, profile, radius) if width and profile and radius else ""
                out[oid]["wants"].append(" ".join(x for x in (brand, model, size) if x) + (" × %d" % qty if qty else ""))
    lost = set(ids) - set(out)
    if lost:                                                    # deleted after the tyres came (the owner 2026-11-28): its fee still counts
        from .. import point_arrival
        for oid, d in point_arrival.deleted(conn).items():
            if oid in lost:
                out[oid] = {"label": d["label"], "client": d["client"], "phone": "", "stage": point_arrival.DELETED, "kind": "", "code": "",
                            "items": [], "wants": [], "pieces": 0, "deleted": True}
    return out


def _card(cards: Dict[int, dict], order_id: int) -> dict:
    """The card of `order_id`, or a stub when the order is gone (its sale stays in the report)."""
    return cards.get(order_id) or {"label": str(order_id), "client": "", "phone": "", "stage": "—", "kind": "", "code": "",
                                   "items": [], "wants": [], "pieces": 0}


def _digits(text) -> str:
    return re.sub(r"\D", "", str(text or ""))


def _matches(q: str, card: dict) -> bool:
    if not q:
        return True
    low = q.lower()
    if low.lstrip("№ ") and low.lstrip("№ ") in card["label"].lower():
        return True
    if low in (card["client"] or "").lower() or any(low in i["name"].lower() for i in card["items"]):
        return True
    digits = _digits(q)
    return len(digits) >= 3 and digits in _digits(card["phone"])


def _sorted(rows: List[dict], f: dict, amount: str) -> List[dict]:
    key = (lambda r: (r[amount] or 0, r["day"])) if f["sort"] == "sum" else (lambda r: (r["day"], r["order"] or 0))
    return sorted(rows, key=key, reverse=f["dir"] == "desc")


def _pay_ok(entry, f: dict) -> bool:
    """«Выплата»: active — something is owed or held back on it; paid — settled to the kopeck; all."""
    if f["pay"] == "all":
        return True
    status = entry["status"] if entry else "unpaid"
    due = entry["due"] if entry else 1
    return status == "paid" if f["pay"] == "paid" else due != 0


def build(conn, point_id: int, args, today: str) -> dict:
    """One count (order_report.build) per screen: its period holds the list, the ledger since LEDGER_FROM and the month of «KPI»."""
    default_from = point_payouts.period_from(conn, point_id)
    f = _filters(args, today, default_from)
    view = empty(args, today)
    view["f"] = f
    upto = min(f["to"], today)
    k_first, k_last = _month_bounds(f["km"])
    start = min(f["from"], point_payouts.LEDGER_FROM, k_first)
    end = max(f["to"], upto, min(k_last, today))
    report = order_report.build(conn, start, end)
    entries = point_payouts.items(conn, f["from"], f["to"], point_id, report)
    view["debt"] = point_payouts.balance(conn, point_id, upto, report)
    view["debt_day"] = upto
    closed = point_payouts.last_close(conn, point_id)
    view["closed"] = {"upto": closed["upto"], "since": closed["since"]} if closed else None     # «Рассчитано по …, текущий период с …» (the office's closing)
    view["request"] = point_payouts.last_request(conn, point_id, view["debt"]["items"])
    from .. import point_cash                               # «Сняли с кассы» (ТЗ стр. 107): the limit now and the point's withdrawals of the list's period
    view["cash_limit"] = point_cash.over_limit(conn)
    view["cash_room"] = max(0.0, round(view["debt"]["total"] + view["cash_limit"], 2)) if upto == today else None
    view["cash"] = point_cash.listing(conn, f["from"], f["to"], point_id)
    rates = order_report.point_rates_now(conn, point_id, upto)
    if upto < order_report.BONUS_FROM:                      # the bonuses start on BONUS_FROM (the owner 2026-11-25): their rates of that day
        later = order_report.point_rates_now(conn, point_id, order_report.BONUS_FROM)
        rates.update({k: later[k] for k in ("handoff_fee", "oth_sale_fee", "kpi_orders", "kpi_tyres", "kpi_bonus")})
    view["rates"] = rates
    view["changes"] = changes_day(conn, point_id, f["tab"], today)
    view["bonus_from"] = order_report.BONUS_FROM
    view["issue_per_tyre_from"] = order_report.POINT_FEE_PER_TYRE_FROM
    view["filtered"] = sum(1 for on in (f["q"], f["from"] != default_from, f["to"] != today, f["pay"] != "active",
                                        f["deal"] != "all", f["sort"] != "date", f["dir"] != "desc") if on)
    view["income"] = {"issue": round(sum(e["issue"] for e in entries), 2), "bonus": round(sum(e["handoff"] + e["oth"] for e in entries), 2),
                      "kpi": round(sum(e["kpi"] for e in entries), 2), "adj": round(sum(e["adj"] for e in entries), 2), "orders": []}
    view["income"]["total"] = round(sum(view["income"][k] for k in ("issue", "bonus", "kpi", "adj")), 2)
    view["adjust"] = [e for e in entries if e["kind"] == "adj"]
    by_order = {e["order"]: e for e in entries if e["order"]}     # one item an order: the end of the chain of its tyres
    if f["tab"] == "income":
        cards = _cards(conn, [e["order"] for e in entries if e["kind"] == "order"])
        rows = []
        for e in entries:
            if e["kind"] != "order" or not (e["issue"] or e["paid_sum"]) or not _pay_ok(e, f):
                continue
            card = _card(cards, e["order"])
            if _matches(f["q"], card):
                rows.append(dict(e, card=card))
        view["rows"] = _sorted(rows, f, "issue")
        waiting = order_report.waiting(conn, today, point_id)           # «к начислению»: shown apart, not in the sums above
        cards = _cards(conn, [w["order"] for w in waiting])
        view["waiting"] = [dict(w, card=_card(cards, w["order"])) for w in waiting]
        view["waiting_sum"] = round(sum(w["expected"] for w in waiting), 2)
    elif f["tab"] == "bonus":
        view["rows"] = _bonus_rows(conn, point_id, f, by_order, rates)
    else:
        view["kpi"] = _kpi(report, conn, point_id, f["km"], today)
    return view


def _bonus_rows(conn, point_id: int, f: dict, by_order: Dict[int, dict], rates: Dict[str, float]) -> List[dict]:
    """«Бонусы»: the clients the point handed over (its handoffs and «Откуда клиент» = the point, of the period) and the tyres it sold from
    «На ОТХ», each with its bonus: the counted one of a closed deal, the expected one (the rate a tyre × the pieces of the order) of a deal
    in work, none of a failed one. The positions and the wishes, never the comment of the order nor a price."""
    end = f["to"] + "T23:59:59"
    handed = {r[0] for r in conn.execute("SELECT order_id FROM order_handoff WHERE point_id = ? AND created_at >= ? AND created_at <= ?",
                                         (point_id, f["from"], end))}
    handed |= {r[0] for r in conn.execute("SELECT order_id FROM order_source_point WHERE point_id = ? AND at >= ? AND at <= ?",
                                          (point_id, f["from"], end))}
    bonus = {oid for oid, e in by_order.items() if e["handoff"] or e["oth"]}
    cards = _cards(conn, handed | bonus)
    per_tyre = f["to"] >= order_report.HANDOFF_PER_TYRE_FROM
    whole, taken = order_report.oth_pieces(conn, handed | bonus)            # the tyres from its own «На ОТХ»: no bonus of a handed client
    rows = []
    for oid in handed | bonus:
        card = _card(cards, oid)
        if not _matches(f["q"], card):
            continue
        entry = by_order.get(oid)
        if entry and (entry["handoff"] or entry["oth"]):
            deal, amount, expected = "done", round(entry["handoff"] + entry["oth"], 2), False
        elif card["kind"] == "lost" or card["code"] == "cancel":
            deal, amount, expected = "lost", 0.0, False
        elif card["kind"] == "won":
            deal, amount, expected = "done", None, False             # closed outside the period: its bonus is in that period
        else:
            deal, expected = "work", True
            own = order_report.from_oth(oid, ("id", int(point_id)), card["pieces"], whole, taken).get(int(point_id), 0)
            rest = max(card["pieces"] - own, 0)
            amount = round(rates["handoff_fee"] * rest, 2) if per_tyre else (rates["handoff_fee"] if rest else 0.0)
        if f["deal"] != "all" and deal != f["deal"]:
            continue
        if deal == "done" and amount and not _pay_ok(entry, f) or deal != "done" and f["pay"] == "paid":
            continue
        kinds = []
        if oid in handed or (entry and entry["handoff"]):
            kinds.append("переданный клиент")
        if entry and entry["oth"]:
            kinds.append("продажа с ОТХ")
        rows.append({"order": oid, "day": entry["day"] if entry else "", "card": card, "deal": deal, "deal_name": DEALS[deal],
                     "amount": amount, "expected": expected, "entry": entry, "kinds": ", ".join(kinds)})
    for r in rows:
        r["sort_day"] = r["day"] or ""
    key = (lambda r: (r["amount"] or 0, r["sort_day"])) if f["sort"] == "sum" else (lambda r: (r["sort_day"], r["order"]))
    return sorted(rows, key=key, reverse=f["dir"] == "desc")


def _kpi(report: dict, conn, point_id: int, month: str, today: str) -> dict:
    """The month's KPI of the point from the screen's count: the closed orders and tyres of its handed clients, the cycles, the next one."""
    first, last = _month_bounds(month)
    # the owner 2026-11-27: the texts show the premium of the office's settings, never «+0 ₽» of a month before KPI_FROM (no premium then)
    rates = order_report.point_rates_now(conn, point_id, max(first, order_report.KPI_FROM))
    count = {"orders": 0, "tyres": 0, "cycles": 0, "need_orders": int(rates["kpi_orders"]), "need_tyres": int(rates["kpi_tyres"]),
             "bonus": rates["kpi_bonus"], "fee": 0.0}
    key = ("id", int(point_id))
    count = report["kpi"]["progress"].get(key, {}).get(month, count)
    premiums = [dict(p) for p in report["kpi"]["premiums"].get(key, []) if p["month"] == month]
    paid = point_payouts.paid_items(conn, [point_id])
    for p in premiums:
        p["paid"] = paid.get((point_id, p["item"]))
    if not count.get("bonus") and first < order_report.KPI_FROM:
        count = dict(count, bonus=rates["kpi_bonus"])
    # the owner 2026-11-27 («ИЛИ»): toward the next premium — the orders and the tyres over those of the premiums got (one order of 45 tyres
    # → 9 of 36, 27 to go); either one reaching its threshold gives it
    # the next premium comes at (cycles + 1) × the threshold of either: 45 tyres in 1 order, 1 premium → 27 tyres or 19 orders to go;
    # the bars show the way to it (threshold − left), never below 0
    orders_left = max((count["cycles"] + 1) * count["need_orders"] - count["orders"], 1)
    tyres_left = max((count["cycles"] + 1) * count["need_tyres"] - count["tyres"], 1)
    in_orders = max(count["need_orders"] - orders_left, 0)
    in_tyres = max(count["need_tyres"] - tyres_left, 0)
    return dict(count, month=month, premiums=premiums,
                cycle_orders=in_orders, cycle_tyres=in_tyres, orders_left=orders_left, tyres_left=tyres_left,
                pct_orders=min(100, int(in_orders * 100 / max(count["need_orders"], 1))),
                pct_tyres=min(100, int(in_tyres * 100 / max(count["need_tyres"], 1))),
                sets=round(count["need_tyres"] / 4),
                steps=[{"orders": count["need_orders"] * n, "tyres": count["need_tyres"] * n, "fee": round(count["bonus"] * n, 2)}
                       for n in (1, 2, 3)],
                example=_kpi_example(rates, count), kpi_from=order_report.KPI_FROM, kpi_from_text=long_day(order_report.KPI_FROM),
                started=last >= order_report.KPI_FROM, this_month=month == today[:7])


def _kpi_example(rates: Dict[str, float], count: dict) -> dict:
    """The example of «KPI» by the office's settings (the owner 2026-11-27: no number of the texts is fixed): one cycle — need_orders
    handed clients bought need_tyres tyres and got them at the point: the fee of the issue, the bonus of the handed clients, the premium."""
    tyres = count["need_tyres"]
    issue = round(rates["point_fee"] * tyres, 2)
    handoff = round(rates["handoff_fee"] * tyres, 2)
    total = round(issue + handoff + count["bonus"], 2)
    return {"orders": count["need_orders"], "tyres": tyres, "sets": round(tyres / 4), "issue": issue, "handoff": handoff,
            "kpi": count["bonus"], "total": total, "set_fee": round(rates["point_fee"] * 4, 2), "set_handoff": round(rates["handoff_fee"] * 4, 2),
            "twice": issue > 0 and total >= issue * 2}
