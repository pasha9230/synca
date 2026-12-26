"""«Дашборд 2.0», the blocks of the mockup 2026-12-07 (the owner 2026-12-08: «Дашборд уже лучше. Дорабатывай»): the one-line summary,
«Что сделать» (the signals as actions, each with a link into the working section), «Куда ушли деньги» (the turnover → the purchase →
«наценка» → the expenses → the net → the shares of the participants) and «Объём × наценка на шину» by size.

Nothing here is a formula of its own: every figure is one the page already has (finance_dash.dashboard: `now`, `before`, `sizes`, the
signals, the waterfall of finance_dash_charts) or «Раздел прибыли» (finance_split.compute: the shares of the participants) for the same
days. Read only."""
from __future__ import annotations

from typing import Dict, List, Optional

from . import finance

# the working section of each signal of finance_dash.signals (the key before «:»)
LINKS = {"drop": ("/analytics", "Аналитика продаж"), "refuse": ("/points/payouts", "Выплаты точкам"),
         "avito": ("/economics/ads", "Аналитика рекламы"), "low_margin": ("/settings/channels/general", "Бренды и наценки"),
         "no_stock": ("/catalog", "Каталог"), "brand": ("/settings/channels/general", "Бренды и наценки")}
MATRIX_SIZES = 12
QUADRANTS = (("raise", "Поднять цену", "много продаём, наценка ниже средней"), ("keep", "Держать", "много продаём, наценка выше средней"),
             ("push", "Продвигать", "наценка выше средней, продаём мало"), ("drop", "Пересмотреть", "мало продаём, наценка ниже средней"))


def _rel(c: Optional[dict]) -> str:
    if not c or c.get("rel") is None or round(c["rel"], 1) == 0:
        return ""
    return " (%s%s %%)" % ("+" if c["rel"] > 0 else "−", ("%g" % round(abs(c["rel"]), 1)).replace(".", ","))


def _short(value) -> str:
    v = abs(value or 0)
    sign = "−" if (value or 0) < 0 else ""
    if v >= 1e6:
        return sign + ("%.2f" % (v / 1e6)).rstrip("0").rstrip(".").replace(".", ",") + " млн ₽"
    if v >= 1e3:
        return sign + "%d тыс ₽" % round(v / 1e3)
    return sign + finance._money(v)


# the figures of the page that are the profit (or give it with the others: «Доля расходов в наценке»), and the rows that hold them
PROFIT_KEYS = frozenset({"profit", "prev_profit", "net", "margin", "net_margin", "expense_share", "profit_per_tyre", "net_per_tyre"})


def without_sums(d: dict, profit: bool = True, bonus: bool = True) -> dict:
    """The page's data for who may not see the profit / the supplier's bonus («Роли и права»): the hidden figures are taken out of the cards,
    the tables, the plan, the signals and the data of the charts (they lie in the page as JSON); the turnover, the tyres, the expenses stay."""
    hidden = (PROFIT_KEYS if not profit else frozenset()) | (frozenset({"terms"}) if not bonus else frozenset())
    if not hidden:
        return d
    cut = lambda rows: [{k: v for k, v in r.items() if k not in hidden} for r in rows or []]                  # noqa: E731
    keep = lambda rows: [c for c in rows or [] if c["key"] not in hidden]                                    # noqa: E731
    signals = [s for s in d["signals"] if profit or s["key"].split(":", 1)[0] != "low_margin"]
    if not bonus:                                                       # «Условия расчёта» are closed to them: no link there
        signals = [dict(s, href="") if s["key"] == "no_terms" else s for s in signals]
    out = dict(d, cards=keep(d["cards"]), signals=signals, **{k: cut(d[k]) for k in ("weeks", "models", "sizes", "points", "accounts")})
    out.update({k: {x: v for x, v in d[k].items() if x not in hidden} for k in ("now", "before")})
    if not bonus:
        out.update(terms=None, terms_accounts={})
    if d.get("plan"):
        rows = keep(d["plan"]["rows"])
        out["plan"] = dict(d["plan"], rows=rows) if rows else None
    ch = d.get("charts")
    if ch:
        out["charts"] = dict(ch, kpis=keep(ch["kpis"]), sizes=cut(ch["sizes"]), brands=cut(ch["brands"]), signals=signals,
                             waterfall=ch["waterfall"] if profit else [],
                             trend=dict(ch["trend"], days=cut(ch["trend"]["days"]), weeks=cut(ch["trend"]["weeks"])))
    return out


PERIOD_WORDS = {"week": "Неделя", "month": "Месяц", "custom": "Период"}


def headline(d: dict) -> dict:
    """«Месяц: оборот 965 тыс ₽ (−4 %), чистая 106 тыс ₽ (+12 %), шин 94. Главное: …» — the cards and the first signal."""
    cards = {c["key"]: c for c in d["cards"]}
    now = d["now"]
    net = ", чистая %s%s" % (_short(now["net"]), _rel(cards.get("net"))) if "net" in now else ""             # hidden: without_sums
    text = "%s: оборот %s%s%s, шин %d." % (PERIOD_WORDS.get(d["kind"], "Период"), _short(now["revenue"]), _rel(cards.get("revenue")), net,
                                           now["pieces"])
    main = next((s for s in d["signals"] if s["level"] == "warn"), d["signals"][0] if d["signals"] else None)
    return {"text": text, "main": main["title"] if main else "", "compare": "%s — %s" % (d["prev_start"], d["prev_end"])}


def actions(conn, d: dict, today: str) -> List[dict]:
    """«Что сделать»: the signals of the page (the warnings first), each with the link into its section. No «На точке дольше N дней»:
    the owner removed such a threshold 2026-11-26 (the orders move to «Согласование возврата» / ОТХ by themselves)."""
    out = []
    for s in d["signals"]:
        href, link = s.get("href"), s.get("link")
        if href is None:
            href, link = LINKS.get(s["key"].split(":", 1)[0], ("", ""))
        out.append(dict(s, href=href, link=link or "Открыть"))
    return sorted(out, key=lambda a: 0 if a["level"] == "warn" else 1)


def money_flow(conn, d: dict) -> Optional[dict]:
    """«Куда ушли деньги»: the turnover, the purchase (the turnover − «наценка»), «наценка», the steps of the waterfall to the net, and the
    shares of the participants of «Раздел прибыли» for the same days (only with no slice: the shares are of the whole channel)."""
    now = d["now"]
    if "profit" not in now or not now["revenue"] and not now["expenses"]:
        return None
    steps = [{"name": "Выручка (оборот)", "amount": now["revenue"], "total": True},
             {"name": "Закупка и прочее до наценки", "amount": round(now["profit"] - now["revenue"], 2), "total": False}]
    for s in (d.get("charts") or {}).get("waterfall") or []:
        steps.append({"name": s["name"], "amount": s["amount"], "total": bool(s.get("total"))})
    people = []
    if not d["chosen"]:
        from . import finance_split
        try:
            split = finance_split.compute(conn, d["start"], d["end"])
            people = [{"name": p["name"], "share": p["share"], "result": p["result"], "todo": p["todo"]} for p in split["people"]
                      if abs(p["share"]) >= 0.01 or abs(p["result"]) >= 0.01]
        except finance.FinanceError:
            people = []
    return {"steps": steps, "people": people, "margin": now.get("margin")}


def matrix(d: dict) -> Optional[dict]:
    """«Объём × наценка на шину»: the sizes sold most (the page's top) split by the middle of the tyres sold and the average «наценка» on a
    tyre of the period into four groups."""
    sizes = [s for s in d["sizes"] if s.get("profit_per_tyre") is not None][:MATRIX_SIZES]
    avg = d["now"].get("profit_per_tyre")
    if len(sizes) < 2 or avg is None:
        return None
    counts = sorted(s["pieces"] for s in sizes)
    mid = counts[len(counts) // 2]
    groups = {k: [] for k, _n, _t in QUADRANTS}
    for s in sizes:
        many, high = s["pieces"] >= mid, s["profit_per_tyre"] >= avg
        groups["keep" if many and high else "raise" if many else "push" if high else "drop"].append(s)
    return {"avg": avg, "mid": mid, "groups": [{"key": k, "name": n, "text": t, "rows": groups[k]} for k, n, t in QUADRANTS],
            "points": [{"x": s["pieces"], "y": s["profit_per_tyre"], "name": s["name"]} for s in sizes]}
