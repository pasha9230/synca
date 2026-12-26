"""«Аналитика → Дашборд → План» (the owner 2026-12-08, «Дашборд 2.0»): the plan of a month — the turnover, the net profit and the tyres
sold — and the progress of the month against it: the fact, % of the plan and the forecast by the pace (the fact ÷ the days gone × the days
of the month). Only the administrator (owner) sets a plan; the partner sees it. Every change goes to the journal (finance_event, kind
«dash_plan»). Nothing here changes a figure of the page: the fact is finance_dash.summary of the days of the month, the same numbers as
the cards «Оборот», «Чистая прибыль» and «Шин продано» for those days.

No plan is in the code (a public repository: the figures of the business are not put here) — the administrator enters it on «План»."""
from __future__ import annotations

import calendar
import json
import re
from datetime import date
from typing import Dict, List, Optional

from . import finance

PLANS_KEY = "finance_dash_plans"
EVENT_KIND = "dash_plan"
# what the plan holds: (key, name, kind)
TARGETS = (("revenue", "Оборот", "money"), ("net", "Чистая прибыль", "money"), ("pieces", "Шин продано", "count"))
LIMITS = {"revenue": (0, 1e9), "net": (0, 1e9), "pieces": (0, 1e6)}
MONTH = re.compile(r"^(20[2-9]\d)-(0[1-9]|1[0-2])$")
MONTH_NAMES = ("Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь")


def month_name(month: str) -> str:
    found = MONTH.match(month or "")
    return "%s %s" % (MONTH_NAMES[int(found.group(2)) - 1], found.group(1)) if found else month


def _saved(conn) -> Dict[str, dict]:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (PLANS_KEY,)).fetchone()
    try:
        got = json.loads(row[0]) if row else {}
    except ValueError:
        got = {}
    return got if isinstance(got, dict) else {}


def _clean(plan) -> dict:
    out = {}
    for key, _name, kind in TARGETS:
        value = (plan or {}).get(key) if isinstance(plan, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            low, high = LIMITS[key]
            if low < value <= high:
                out[key] = int(value) if kind == "count" else float(value)
    return out


def plans(conn) -> Dict[str, dict]:
    """Every month with a plan: {month: {key: value}}; a month saved empty has no plan."""
    out = {}
    for month, plan in _saved(conn).items():
        if MONTH.match(str(month)):
            out[month] = _clean(plan)
    return {m: p for m, p in sorted(out.items(), reverse=True) if p}


def plan_of(conn, month: str) -> dict:
    return plans(conn).get(month, {})


def _value(raw: str, key: str, name: str, kind: str) -> Optional[float]:
    text = re.sub(r"[\s ₽]", "", str(raw or "")).replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise finance.FinanceError("%s: напишите число." % name)
    low, high = LIMITS[key]
    if not low <= value <= high or (kind == "count" and value != int(value)):
        raise finance.FinanceError("%s: %s от %s до %s." % (name, "целое число" if kind == "count" else "число", low, "%g" % high))
    if not value:
        return None                                   # 0 = no plan of this figure
    return int(value) if kind == "count" else round(value, 2)


def _show(kind: str, value) -> str:
    if value is None:
        return "—"
    return finance._money(value) if kind == "money" else "%d шт" % value


def save_plan(conn, month: str, form: Dict[str, str], now: str, author: str) -> dict:
    """The plan of a month from the form (empty fields — no plan of that figure); a wrong value refuses all, nothing saved."""
    month = str(month or "").strip()
    if not MONTH.match(month):
        raise finance.FinanceError("Месяц: выберите месяц.")
    new = {}
    for key, name, kind in TARGETS:
        value = _value(form.get(key, ""), key, name, kind)
        if value is not None:
            new[key] = value
    old = plan_of(conn, month)
    if old == new:
        return new
    saved = _saved(conn)
    saved[month] = new
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (PLANS_KEY, json.dumps(saved, sort_keys=True)))
    changed = ["%s: %s → %s" % (name, _show(kind, old.get(key)), _show(kind, new.get(key)))
               for key, name, kind in TARGETS if old.get(key) != new.get(key)]
    finance._event(conn, now, author, EVENT_KIND, int(month.replace("-", "")), "plan",
                   "План на %s: %s" % (month_name(month).lower(), "; ".join(changed)))
    conn.commit()
    return new


def without_net(text: str) -> str:
    """A record of the journal without the sums of the net profit («Чистая прибыль: было → стало» is one of its parts)."""
    head, _, rest = text.partition(": ")
    parts = ["Чистая прибыль: изменена" if p.startswith("Чистая прибыль: ") else p for p in rest.split("; ")]
    return head + ": " + "; ".join(parts) if rest else text


def journal(conn, limit: int = 50) -> List[dict]:
    return [{"at": r[0], "author": r[1], "text": r[2]} for r in conn.execute(
        "SELECT at, author, text FROM finance_event WHERE kind = ? ORDER BY id DESC LIMIT ?", (EVENT_KIND, limit))]


# ---- the progress of a month ------------------------------------------------------------------------------------------------------------

def month_days(month: str) -> tuple:
    """(the first day, the last day, the days) of «YYYY-MM»."""
    y, m = int(month[:4]), int(month[5:7])
    n = calendar.monthrange(y, m)[1]
    return date(y, m, 1).isoformat(), date(y, m, n).isoformat(), n


def progress(conn, month: str, today: str, fact_of) -> Optional[dict]:
    """The plan of `month` against its fact: `fact_of(start, end)` gives finance_dash.summary of the days (the same figures as the cards).
    The days gone: from the 1st to today (today counts), all of a month that is over; a month not begun — None. The forecast = the fact ÷
    the days gone × the days of the month (a month that is over: the fact). No plan of the month — None."""
    plan = plan_of(conn, month)
    if not plan:
        return None
    first, last, days = month_days(month)
    if today < first:
        return None
    to = min(last, today)
    gone = (date.fromisoformat(to) - date.fromisoformat(first)).days + 1
    fact = fact_of(first, to)
    rows = []
    for key, name, kind in TARGETS:
        if key not in plan:
            continue
        value = fact.get(key) or 0
        forecast = value if gone >= days else value / gone * days
        forecast = int(round(forecast)) if kind == "count" else round(forecast, 2)
        target = plan[key]
        rows.append({"key": key, "name": name, "kind": kind, "plan": target, "fact": value, "forecast": forecast,
                     "pct": round(100.0 * value / target, 1), "forecast_pct": round(100.0 * forecast / target, 1),
                     "left": round(target - value, 2) if kind == "money" else target - value})
    return {"month": month, "name": month_name(month), "first": first, "to": to, "gone": gone, "days": days, "over": gone >= days,
            "rows": rows}
