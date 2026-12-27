"""The charts of «Аналитика → Дашборд» (the owner 2026-12-02: «графики разных видов, красиво оформленные и понятные»; the mock-up agreed).

Only an arrangement of the figures the panel already counts, never a formula of its own:
- the sales, «наценка», the expenses and the net: finance_dash (`facts`, `summary`, `group`, `account_lines`, `weeks`), so a chart sums to
  the card above it;
- «Начислено точкам» and «Выдано»: the items of «Выплаты точкам» (point_payouts.items on point_payouts.ledger_report — the same count);
- «Деньги по неделям»: ДДС (finance_ledger.dds by week; its rows of the panel are counted for the look and not saved: read only);
- «Путь заказа»: the orders created in the period (as analytics.funnel takes them) and the stages they reached by their journal, by the role
  of the stage (orders.ROLES); «Отмена» / «Невыкуп» of them by «Реализация» (order_sheet.realization, «О» / «Н»).
Read only. A slice the source cannot be cut by is said («в срезе не считается»), never guessed."""
from __future__ import annotations

import json
from itertools import zip_longest
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import finance_dash as fd
from .order_receipt import plural

WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
SEASONS = ("Зима", "Лето", "Всесезон")
NO_SEASON = "не указан"
STEPS = (("new", "Новые"), ("placed", "Оформлены"), ("moving", "Едут"), ("at_point", "На точке"), ("done", "Выданы"))
# the role of a stage → how far on the way an order on it has come (orders.ROLES); «Отмена» moves it nowhere
ROLE_STEP = {"from_point": 0, "new": 0, "talk": 0, "wait": 0, "placed": 1, "moving": 2, "at_point": 3, "oth": 3, "return_agree": 3,
             "return_given": 3, "return": 3, "shipped": 4, "done": 4}
ITEM_SLICES = ("brand", "model", "size", "diameter", "season")
WATERFALL_TOP = 4
DAYS_MAX = 62                       # longer periods open on the weeks


def _days(start: str, end: str) -> List[str]:
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


def _orders(n: int) -> str:
    return "%d %s" % (n, plural(n, ("заказ", "заказа", "заказов")))


def _dm(day: str) -> str:
    return "%s.%s" % (day[8:10], day[5:7])


def _monday(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def by_day(f: dict, start: str, end: str, chosen: Dict[str, str]) -> List[dict]:
    """Each day of start..end: the sum of the sales of `summary` (the same rows, the same filter)."""
    got = {day: {"day": day, "revenue": 0.0, "profit": 0.0, "pieces": 0} for day in _days(start, end)}
    for r in f["sales"]:
        if r["day"] in got and fd.matches(r, chosen):
            line = got[r["day"]]
            line["revenue"] += r["revenue"]
            line["profit"] += r["profit"]
            line["pieces"] += r["pieces"]
    out = list(got.values())
    for line in out:
        line["revenue"], line["profit"] = round(line["revenue"], 2), round(line["profit"], 2)
    return out


def _week_cuts(start: str, end: str) -> List[dict]:
    """The weeks (Monday to Sunday) of the period, each cut to it."""
    out, day = [], start
    while day <= end:
        last = min((date.fromisoformat(_monday(day)) + timedelta(days=6)).isoformat(), end)
        out.append({"start": day, "end": last, "label": _dm(day) + ("–" + _dm(last) if last != day else "")})
        day = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    return out


def trend(f: dict, d: dict) -> dict:
    """«Оборот и наценка»: by day and by week of the period; the period before (of the same length) day by day under it."""
    cur = by_day(f, d["start"], d["end"], d["chosen"])
    shown = d.get("compare", "prev") != "none"
    old = by_day(f, d["prev_start"], d["prev_end"], d["chosen"]) if shown else []
    none = {"day": "", "revenue": 0.0, "profit": 0.0}            # the period before is shorter (a month back: 31 days against 30)
    days = [{"label": _dm(c["day"]), "day": c["day"], "revenue": c["revenue"], "profit": c["profit"], "pieces": c["pieces"],
             "prev_day": o["day"], "prev_revenue": o["revenue"], "prev_profit": o["profit"]}
            for c, o in zip_longest(cur, old[:len(cur)], fillvalue=none)]
    weeks = []
    for w in _week_cuts(d["start"], d["end"]):
        inside = [x for x in days if w["start"] <= x["day"] <= w["end"]]
        weeks.append(dict(w, **{k: round(sum(x[k] for x in inside), 2) for k in ("revenue", "profit", "prev_revenue", "prev_profit")},
                          pieces=sum(x["pieces"] for x in inside)))
    return {"days": days, "weeks": weeks, "step": "day" if len(days) <= DAYS_MAX else "week", "prev": shown}


def heat(days: List[dict], start: str, end: str) -> dict:
    """«Когда продаём»: the tyres of each day, the weekdays × the weeks of the period (a day out of it: None)."""
    cols = _week_cuts(start, end)
    by = {x["day"]: x for x in days}
    rows = []
    for wd, name in enumerate(WEEKDAYS):
        cells = []
        for w in cols:
            day = (date.fromisoformat(_monday(w["start"])) + timedelta(days=wd)).isoformat()
            x = by.get(day)
            cells.append({"day": day, "label": _dm(day), "pieces": x["pieces"], "revenue": x["revenue"]} if x else None)
        rows.append({"name": name, "cells": cells})
    top = max([x["pieces"] for x in days] + [0])
    for row in rows:                                     # the shade of a cell: 0 — none sold, 1..6 — a sixth of the busiest day each
        for c in row["cells"]:
            if c is not None:
                c["level"] = 0 if not top or c["pieces"] <= 0 else min(6, 1 + int(5.999 * c["pieces"] / top))
    return {"cols": [w["label"] for w in cols], "rows": rows, "max": top}


def seasons(f: dict, d: dict) -> List[dict]:
    """The tyres sold by season, week by week of the period (an imported row has no season: «не указан»)."""
    sales = [r for r in fd._within(f["sales"], d["start"], d["end"]) if fd.matches(r, d["chosen"])]
    out = []
    for w in _week_cuts(d["start"], d["end"]):
        line = {"label": w["label"], "start": w["start"], "end": w["end"], **{s: 0 for s in SEASONS}, NO_SEASON: 0}
        for r in sales:
            if w["start"] <= r["day"] <= w["end"]:
                key = r["season"] if r["season"] in SEASONS else NO_SEASON
                line[key] += r["pieces"]
        out.append(line)
    return out


def brands(f: dict, d: dict) -> List[dict]:
    """The brands by the tyres sold (finance_dash.group): the first TOP and «Прочие» together."""
    sales = [r for r in fd._within(f["sales"], d["start"], d["end"]) if fd.matches(r, d["chosen"])]
    lines = fd.group(sales, "brand")
    out = [{"name": g["name"], "pieces": g["pieces"], "revenue": g["revenue"], "profit": g["profit"], "profit_per_tyre": g["profit_per_tyre"]}
           for g in lines[:fd.TOP]]
    rest = lines[fd.TOP:]
    if rest:
        pieces, profit = sum(g["pieces"] for g in rest), round(sum(g["profit"] for g in rest), 2)
        out.append({"name": "Прочие (%d)" % len(rest), "pieces": pieces, "revenue": round(sum(g["revenue"] for g in rest), 2), "profit": profit,
                    "profit_per_tyre": fd._div(profit, pieces), "other": True})
    return out


def waterfall(f: dict, d: dict) -> List[dict]:
    """«Из наценки в чистую прибыль»: наценка − the expenses (by article, whole period only) + the corrections = the net of the card.
    In a slice the expenses are a share of the accounts' (finance_dash.summary): one step. The steps always sum to the card."""
    now = d["now"]
    steps = [{"name": "Наценка", "amount": now["profit"], "total": True}]
    if not d["chosen"]:
        arts: Dict[str, float] = {}
        for e in fd._within(f["expenses"], d["start"], d["end"]):
            arts[e["article"]] = arts.get(e["article"], 0.0) + e["amount"]
        adj = sum(a["amount"] for a in fd._within(f["adjusts"], d["start"], d["end"]))
        top = sorted(arts.items(), key=lambda x: -x[1])
        parts = [{"name": n, "amount": -round(v, 2)} for n, v in top[:WATERFALL_TOP]]
        if top[WATERFALL_TOP:]:
            parts.append({"name": "Прочие расходы", "amount": -round(sum(v for _, v in top[WATERFALL_TOP:]), 2)})
        if adj:
            parts.append({"name": "Корректировки", "amount": round(adj, 2)})
        if abs(sum(p["amount"] for p in parts) + now["expenses"]) < 0.02:      # the same as the card: by article; else one step
            return steps + [p for p in parts if p["amount"]] + [{"name": "Чистая прибыль", "amount": now["net"], "total": True}]
    if now["expenses"]:
        steps.append({"name": "Расходы", "amount": -now["expenses"]})
    return steps + [{"name": "Чистая прибыль", "amount": now["net"], "total": True}]


# ---- «Выплаты точкам» -------------------------------------------------------------------------------------------------------------------

def point_items(conn, d: dict, first: str, today: str) -> Optional[List[dict]]:
    """The items of «Выплаты точкам» from `first` to the end (one point in the slice «Точка»); None — a slice they cannot be cut by."""
    from . import point_payouts
    chosen = d["chosen"]
    if set(chosen) - {"point"}:
        return None
    point_id = None
    if chosen.get("point"):
        found = conn.execute("SELECT id FROM point WHERE name = ?", (chosen["point"],)).fetchone()
        if not found:                                    # a point of the sales (an import) the panel has not: not counted, not «0 ₽»
            return None
        point_id = found[0]
    report = point_payouts.ledger_report(conn, first, d["end"], today)
    return point_payouts.items(conn, first, d["end"], point_id, report)


def points(d: dict, items: Optional[List[dict]]) -> dict:
    """Per point: «Выдано, шт» and «Начислено» of «Выплаты точкам» of the period, «Невыкуп» of the dashboard (finance_dash.point_lines)."""
    lines: Dict[str, dict] = {}
    for p in d["points"]:
        if p["name"] == fd.NONE:
            continue
        lines[p["name"]] = {"name": p["name"], "sold": p["pieces"], "refused": p["refused"], "cancelled": p["cancelled"],
                            "refuse_pct": p["refuse_pct"], "issued": None, "accrued": None}
    if items is not None:
        for e in items:
            if d["start"] <= e["day"] <= d["end"]:
                line = lines.setdefault(e["point"], {"name": e["point"], "sold": 0, "refused": 0, "cancelled": 0, "refuse_pct": None,
                                                     "issued": None, "accrued": None})
                line["issued"] = (line["issued"] or 0) + int(e.get("issue_pieces") or 0)
                line["accrued"] = round((line["accrued"] or 0.0) + e["total"], 2)
        for line in lines.values():
            line["issued"] = line["issued"] or 0
            line["accrued"] = line["accrued"] or 0.0
    seen = [l for l in lines.values() if l["sold"] or l["refused"] or l["cancelled"] or l["issued"] or l["accrued"]]
    refused = sum(l["refused"] for l in seen)
    whole = sum(l["sold"] + l["refused"] + l["cancelled"] for l in seen)
    avg = fd._pct(refused, whole) if any(l["sold"] for l in seen) else None
    return {"rows": sorted(seen, key=lambda l: (-(l["issued"] or 0), -l["sold"], l["name"])), "avg_refuse_pct": avg,
            "fees": items is not None}


# ---- ДДС ----------------------------------------------------------------------------------------------------------------------------------

def cash(conn, d: dict, today: str) -> Optional[dict]:
    """«Деньги по неделям»: what came into the money of the business, what went out and the money at the end of each week (ДДС). Its rows
    of the panel (finance_dds.refresh) are counted for this look and rolled back: the dashboard writes nothing."""
    from . import finance_ledger
    conn.execute("SAVEPOINT dash_cash")                  # only what this look counted is undone, nothing else of the request
    try:
        got = finance_ledger.dds(conn, d["start"], d["end"], "week", today)
    except Exception:                                   # noqa: BLE001 — ДДС never takes the dashboard down (as finance_dds.expected)
        got = None
    finally:
        conn.execute("ROLLBACK TO dash_cash")
        conn.execute("RELEASE dash_cash")
    if got is None:
        return None
    rep = got["report"]
    buckets = {b["key"]: b for b in got["by_bucket"]}
    weeks = []
    for c in rep["cols"]:
        b = buckets.get(c["key"], {})
        weeks.append({"label": _dm(c["first"]) + ("–" + _dm(c["last"]) if c["last"] != c["first"] else ""), "start": c["first"],
                      "end": c["last"], "in": b.get("income", 0.0), "out": b.get("expense", 0.0), "balance": rep["end"][c["key"]]})
    return {"weeks": weeks, "in": got["total"]["in"], "out": got["total"]["out"], "start": got["total"]["start"], "end": got["total"]["end"],
            "any": any(w["in"] or w["out"] for w in weeks) or bool(got["total"]["start"] or got["total"]["end"])}


# ---- «Путь заказа» ------------------------------------------------------------------------------------------------------------------------

def _stage_roles(conn) -> Dict[str, str]:
    """The name of a stage (as the journal writes it) → its role: every funnel («Воронка 1» first), the old names of 2026-11-03 too."""
    from . import orders
    out: Dict[str, str] = {}
    for s in orders.all_stages(conn):
        if s.get("role"):
            out.setdefault(s["name"], s["role"])
    for code, old in orders.OLD_NAMES_2026_11_03.items():
        out.setdefault(old, code)
    for (detail,) in conn.execute("SELECT detail FROM audit WHERE action = 'stage_renamed'"):   # the renames the panel wrote down
        try:
            found = json.loads(detail)
        except ValueError:
            continue
        if isinstance(found, dict) and found.get("from") and found.get("stage"):
            out.setdefault(str(found["from"]), str(found["stage"]))
    return out


def funnel(conn, d: dict) -> dict:
    """The orders created in the period (as analytics.funnel: a merged order by its first source, an empty «Новый заказ» none), how far
    each came (the farthest stage of its journal or its stage now, by the role) and, of those now on «Отмена» / «На ОТХ», «Отмена» (О) and
    «Невыкуп» (Н) by «Реализация» of the table."""
    from . import analytics, order_sheet
    from .order_merge import first_created, moved_sources
    start, end, chosen = d["start"], d["end"], d["chosen"]
    moved, first = moved_sources(conn), first_created(conn)
    cards = [dict(c, created_at=first.get(c["id"], c["created_at"])) for c in analytics._cards(conn) if c["id"] not in moved]
    cards = [c for c in cards if analytics._in(c["created_at"], start, end)]
    ids = [c["id"] for c in cards]
    extra: Dict[int, tuple] = {}
    items: Dict[int, List[dict]] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        for oid, kind, reason, role in conn.execute("SELECT c.id, c.deal_kind, c.cancel_reason, s.role FROM order_card c JOIN order_stage s "
                                                     "ON s.id = c.stage_id WHERE c.id IN (%s)" % marks, part):
            extra[oid] = (kind, reason, role)
        if set(chosen) & set(ITEM_SLICES):
            for oid, goods, name, brand_key, season, diameter in conn.execute(
                    "SELECT order_id, goods_id, name, brand_key, season, diameter FROM order_item WHERE order_id IN (%s)" % marks, part):
                items.setdefault(oid, []).append({"goods": goods, "name": name, "brand_key": brand_key, "season": season, "diameter": diameter})
    if chosen:
        catalog = fd._catalog(conn, [it["goods"] for found in items.values() for it in found])
        labels = fd._labels(conn, fd.finance_split.settings(conn), ids, {}) if "account" in chosen else {}
        keep = []
        for c in cards:
            card_ok = all(v == {"account": labels.get(c["id"], "") or "без аккаунта", "point": c["point"] or fd.NONE,
                                "manager": c["responsible"] or fd.NO_MANAGER}[k] for k, v in chosen.items() if k not in ITEM_SLICES)
            if not card_ok:
                continue
            wanted = {k: v for k, v in chosen.items() if k in ITEM_SLICES}
            if wanted:
                rows = []
                for it in items.get(c["id"], []):
                    cat = catalog.get(str(it["goods"]), {})
                    size = fd.size_of(it["name"]) if fd.size_of(it["name"]) != fd.NONE else cat.get("size", fd.NONE)
                    rows.append({"brand": cat.get("brand") or fd._brand(it["brand_key"]), "model": cat.get("model") or it["name"] or fd.NONE,
                                 "size": size, "diameter": str(it["diameter"]) if it["diameter"] else fd.NONE,
                                 "season": fd.SEASON_NAMES.get(it["season"], fd.NONE)})
                if not any(fd.matches(r, wanted) for r in rows):
                    continue
            keep.append(c)
        cards = keep
    roles = _stage_roles(conn)
    reached = {c["id"]: ROLE_STEP.get((extra.get(c["id"]) or ("", "", ""))[2] or "", 0) for c in cards}
    wanted_ids = set(reached)
    if wanted_ids:
        for oid, kind, text in conn.execute("SELECT order_id, kind, text FROM order_event WHERE kind IN ('created', 'stage')"):
            if oid in wanted_ids:
                name = analytics._entered(kind, text)
                step = ROLE_STEP.get(roles.get(name or "", ""), 0)
                if step > reached[oid]:
                    reached[oid] = step
    steps = [{"role": role, "name": name, "orders": sum(1 for v in reached.values() if v >= i)} for i, (role, name) in enumerate(STEPS)]
    cancelled = refused = 0
    for c in cards:
        kind, reason, role = extra.get(c["id"], ("", "", ""))
        if role not in ("cancel", "oth"):
            continue
        mark = order_sheet.realization({"id": c["id"], "stage": {"code": role}, "deal_kind": kind, "cancel_reason": reason}, conn)
        if mark == order_sheet.NOT_BOUGHT:
            refused += 1
        elif mark == order_sheet.CANCELLED:
            cancelled += 1
    drops = [(steps[i]["orders"] - steps[i + 1]["orders"], i) for i in range(len(steps) - 1)]
    lost, at = max(drops, key=lambda x: (x[0], -x[1])) if drops else (0, 0)
    worst = {"from": steps[at]["name"], "to": steps[at + 1]["name"], "lost": lost} if lost > 0 else None
    return {"steps": steps, "orders": len(cards), "cancelled": cancelled, "refused": refused,
            "open": sum(1 for c in cards if c["kind"] == "open"), "worst": worst}


# ---- the cards ----------------------------------------------------------------------------------------------------------------------------

def _weekly_avito(conn, f: dict, d: dict) -> List[Optional[float]]:
    out = []
    for w in spark_weeks(d):
        avito = fd.avito_with_expenses(f, w["start"], w["end"], fd.avito_spend(conn, w["start"], w["end"]))
        out.append(fd.summary(f, w["start"], w["end"], d["chosen"], avito).get("avito_per_tyre"))
    return out


def spark_weeks(d: dict) -> List[dict]:
    """The weeks of the sparklines: those of the chart of finance_dash.weeks, the last one left out when it holds 1–2 days only (a week
    just begun looks like a fall)."""
    weeks = d["weeks"]
    if len(weeks) > 2 and fd.days_of(weeks[-1]["start"], weeks[-1]["end"]) <= 2:
        return weeks[:-1]
    return weeks


def kpis(conn, f: dict, d: dict, items: Optional[List[dict]]) -> List[dict]:
    """The 8 cards: the value and its change of finance_dash (compare), a line under it and the weeks of the chart for the sparkline."""
    now, before = d["now"], d["before"]
    cards = {c["key"]: c for c in d["cards"]}
    weeks = spark_weeks(d)
    accrued = accrued_old = None
    spark_fees: List[Optional[float]] = [None] * len(weeks)
    if items is not None:
        # the days of a closed period: the accrual saved at its closing, what was accrued since — on the day of its correction (the owner
        # 2026-12-26). The saved result has no points: in the slice «Точка» the ledger of today stays
        first = min([d["start"], d["prev_start"]] + [w["start"] for w in weeks])
        shown_points = fd.finance_split.points_shown(conn, first, d["end"]) if not d["chosen"] else {"saved": {}, "late": {}}
        saved, late = shown_points["saved"], shown_points["late"]

        def total(a, b):
            return round(sum(e["total"] for e in items if a <= e["day"] <= b and e["day"] not in saved)
                         + sum(v for part in (saved, late) for day, v in part.items() if a <= day <= b), 2)
        accrued, accrued_old = total(d["start"], d["end"]), total(d["prev_start"], d["prev_end"])
        spark_fees = [total(w["start"], w["end"]) for w in weeks]
    shown = d.get("compare", "prev") != "none"                 # «Не сравнивать»: no change on any card
    loss = fd.change("loss_pct", "Невыкуп + отмена", "pct", False, now["loss_pct"], before["loss_pct"] if shown else None)
    fees = fd.change("accrued", "Начислено точкам", "money", None, accrued, accrued_old if shown else None)
    pct = lambda v: ("%s %%" % fd._num(v)) if v is not None else "—"                  # noqa: E731
    out = [
        dict(cards["revenue"], extra=_orders(now["orders"]), spark=[w["revenue"] for w in weeks]),
        dict(cards["profit"], extra="маржинальность " + pct(now["margin"]), spark=[w["profit"] for w in weeks]),
        dict(cards["net"], extra="после всех расходов", spark=[w["net"] for w in weeks]),
        dict(cards["pieces"], extra="%s в день" % fd._num(now["per_day"]), spark=[w["pieces"] for w in weeks]),
        dict(cards["avg_order"], extra=_orders(now["orders"]), spark=[w["avg_order"] for w in weeks]),
        dict(loss, extra="невыкуп %s · отмена %s" % (pct(now["refuse_pct"]), pct(now["cancel_pct"])) if now["pieces"] else "нет продаж за период",
             spark=[w["loss_pct"] for w in weeks]),
        dict(cards.get("avito_per_tyre") or fd.change("avito_per_tyre", "Авито на 1 проданную шину", "money", False, None, None),
             extra=("всего " + fd._money(now["avito"])) if now.get("avito") is not None else "в срезе не считается",
             spark=_weekly_avito(conn, f, d) if now.get("avito") is not None else [None] * len(weeks)),
        dict(fees, extra="из раздела «Выплаты точкам»" if items is not None else "в срезе не считается", spark=spark_fees),
    ]
    for c, title in zip(out, ("Оборот", "Наценка", "Чистая прибыль", "Шин продано", "Средний заказ", "Невыкуп + отмена", "Авито на шину",
                              "Начислено точкам")):
        c["name"] = title
    return out


def build(conn, f: dict, d: dict, today: str) -> dict:
    """Everything the charts of the page draw (the JSON of the template)."""
    now = d["now"]
    first = min(d["weeks"][0]["start"], d["prev_start"]) if d["weeks"] else d["prev_start"]
    items = point_items(conn, d, first, today)
    cards, pts = kpis(conn, f, d, items), points(d, items)
    accrued = next(c["value"] for c in cards if c["key"] == "accrued")
    if accrued is not None and not d["chosen"]:         # by the points: the ledger of today; the card: a closed period as it was closed
        pts["closed_diff"] = round(accrued - sum(e["total"] for e in items if d["start"] <= e["day"] <= d["end"]), 2)
    tr = trend(f, d)
    acc = [{"name": a["name"], "revenue": a["revenue"], "pieces": a["pieces"]} for a in d["accounts"]]
    whole = sum(a["revenue"] for a in acc)
    for a in acc:
        a["share"] = fd._pct(a["revenue"], whole) if whole > 0 else None
    return {"start": d["start"], "end": d["end"], "prev_start": d["prev_start"], "prev_end": d["prev_end"],
            "has_sales": bool(now["pieces"] or now["revenue"]), "kpis": cards,
            "spark_weeks": [_dm(w["start"]) for w in spark_weeks(d)], "trend": tr, "accounts": acc,
            "sizes": [{"name": s["name"], "pieces": s["pieces"], "revenue": s["revenue"], "profit_per_tyre": s["profit_per_tyre"]}
                      for s in d["sizes"]],
            "brands": brands(f, d), "seasons": seasons(f, d), "heat": heat(tr["days"], d["start"], d["end"]),
            "waterfall": waterfall(f, d), "points": pts, "cash": cash(conn, d, today), "funnel": funnel(conn, d),
            "signals": d["signals"], "sliced": bool(d["chosen"])}
