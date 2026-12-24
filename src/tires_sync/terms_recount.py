"""The recount of the sales written with the old rule of «Условия расчёта» (the owner 2026-12-03, calc_terms.kind_of / counted).

Before 2026-12-03 a sale added the supplier's % of every brand to its profit. For a DISCOUNT brand (a markup in «Бренды и наценки») that
discount is inside «Цена MIM» already, so the sale counted it twice. Here the live sales from START on, of a discount brand, get the money
the one rule gives (the same sales.add_sale writes now): the purchase at «Цена MIM» (cost = price), no bonus, ЕЖ as it was, so the profit =
sale − purchase + ЕЖ − commission − promotion. Nothing else of a sale changes (its id, day, point, order: the order keeps its sale_ids).

Safe (the owner: only after he sees «было → станет»): `plan` reads only and lists «заказ / позиция / было ₽ → станет ₽» with the totals and
a token of exactly that list; `apply` rewrites only when the token is the one of the list shown (anything changed in between: refused,
nothing written), each row only if it is still as it was read. Never: November (before START), a closed period (finance_period, «Закрыть
период»), a reversed sale, a bonus brand or a brand the pricing does not tell (calc_terms: unknown → bonus, as before). After the write the
ДДС rows the sales make are made again (finance_dds.refresh: a closed period gets a correction on its first open day, never a change) and
the journal gets «sales_terms_recount» with the list.

Also (the owner 2026-12-24, «ЕЖ есть для всех», calc_terms.general_on): the live sales of a position with no term of «Условия расчёта» on
its day, written with no bonus, get the general ЕЖ of that day (the purchase × ЕЖ %; an older ЕЖ written is replaced: a new version
or «Отменить» of ⚙) — only on the days the general ЕЖ
counts (its version in force on the day; never the verified import nor a closed period)."""
from __future__ import annotations

import hashlib
import json
from typing import List

from . import calc_terms, store

START = "2026-12-01"                     # the owner 2026-12-03: the sales written since the 1st of December; November is never touched
EPS = 0.005


class RecountError(ValueError):
    """Refused; the text says why."""


def _closed(conn, day: str) -> bool:
    from .order_autosale import closed
    return closed(conn, day)


def _order_days(conn) -> dict:
    """{sale id: the day of its order (calc_terms.order_day)} — a sale of an order takes the brand's % in force on the order's day, as
    sales.add_sale writes it (the owner 2026-12-04)."""
    out = {}
    for oid, created, wid, wnum, ids in conn.execute(
            "SELECT id, created_at, webmim_id, webmim_number, sale_ids FROM order_card WHERE sale_ids NOT IN ('', '[]', '[-1]')"):
        try:
            sale_ids = [int(i) for i in json.loads(ids or "[]")]
        except (TypeError, ValueError):
            continue
        day = calc_terms.order_day(conn, {"id": oid, "created_at": created, "webmim_id": wid, "webmim_number": wnum})
        out.update({i: day for i in sale_ids if i > 0})
    return out


def plan(conn) -> dict:
    """{"rows": [{"id", "day", "order", "name", "brand", "pieces", "kind", "was": {cost, bonus, margin}, "will": {…}, "diff"}],
    "was", "will", "diff" (sums of the profit), "skipped_closed" (sales of a discount brand in a closed period, left as they are), "token"}.
    Reading only."""
    pricing = calc_terms.pricing_of(conn)
    days = _order_days(conn)
    terms = calc_terms.list_terms(conn)
    rows, skipped = [], 0
    for r in conn.execute(
            "SELECT id, day, note, name, brand_key, season, diameter, pieces, price_total, sale_total, cost_total, bonus_total, monthly_total,"
            " fee_total, promo_total, margin_total FROM sale WHERE day >= ? AND reversed_at IS NULL ORDER BY day, id",
            (min(START, calc_terms.general_first_day(conn)),)).fetchall():
        (sid, day, note, name, brand, season, diameter, pieces, price, sale, cost, bonus, monthly, fee, promo, margin) = r
        terms_day = days.get(sid) or day
        new_monthly, kind = float(monthly), calc_terms.KIND_NAMES[calc_terms.DISCOUNT]
        general = calc_terms.general_on(pricing, terms_day)
        if (general is not None and abs(float(bonus)) < EPS
                and calc_terms.pick(terms, brand, season, diameter, terms_day) is None):       # no term of its own: the general ЕЖ of its day
            new_cost, new_bonus = round(float(cost), 2), 0.0
            new_monthly = round(float(price) * general / 100.0, 2)
            new_margin = round(float(margin) - float(monthly) + new_monthly, 2)
            kind = "бонус не задан: ЕЖ %s %%" % ("%g" % general).replace(".", ",")
        elif day < START or calc_terms.kind_of(pricing, brand, season, diameter, terms_day) != calc_terms.DISCOUNT:    # % on the order's / sale's day
            continue
        else:
            new_cost, new_bonus = round(float(price), 2), 0.0
            new_margin = round(float(sale) - float(price) + float(monthly) - float(fee) - float(promo), 2)
        if abs(new_cost - cost) < EPS and abs(new_bonus - bonus) < EPS and abs(new_margin - margin) < EPS and abs(new_monthly - monthly) < EPS:
            continue
        if _closed(conn, day):
            skipped += 1
            continue
        rows.append({"id": sid, "day": day, "order": note or "вручную", "name": name, "brand": brand, "pieces": pieces, "kind": kind,
                     "was": {"cost": round(cost, 2), "bonus": round(bonus, 2), "monthly": round(monthly, 2), "margin": round(margin, 2)},
                     "will": {"cost": new_cost, "bonus": new_bonus, "monthly": round(new_monthly, 2), "margin": new_margin},
                     "diff": round(new_margin - margin, 2)})
    was, will = round(sum(x["was"]["margin"] for x in rows), 2), round(sum(x["will"]["margin"] for x in rows), 2)
    token = hashlib.sha256(json.dumps([(x["id"], x["was"], x["will"]) for x in rows], sort_keys=True).encode()).hexdigest()[:16]
    return {"rows": rows, "was": was, "will": will, "diff": round(will - was, 2), "skipped_closed": skipped, "token": token,
            "start": min(START, calc_terms.general_first_day(conn))}


def apply(conn, token: str, now: str, author: str) -> dict:
    """Rewrites the money of the sales of `plan` — only when `token` is the one of the list the person saw. {"changed", "diff", "dds"}."""
    found = plan(conn)
    if not found["rows"]:
        raise RecountError("Пересчитывать нечего: все продажи уже по новому правилу.")
    if not token or token != found["token"]:
        raise RecountError("Список продаж изменился после предпросмотра: ничего не записано. Откройте предпросмотр заново и проверьте.")
    changed: List[dict] = []
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for x in found["rows"]:
            cur = conn.execute(
                "UPDATE sale SET cost_total = ?, bonus_total = ?, monthly_total = ?, margin_total = ? WHERE id = ? AND reversed_at IS NULL"
                " AND ABS(cost_total - ?) < ? AND ABS(bonus_total - ?) < ? AND ABS(monthly_total - ?) < ? AND ABS(margin_total - ?) < ?",
                (x["will"]["cost"], x["will"]["bonus"], x["will"]["monthly"], x["will"]["margin"], x["id"], x["was"]["cost"], EPS,
                 x["was"]["bonus"], EPS, x["was"]["monthly"], EPS, x["was"]["margin"], EPS))
            if cur.rowcount != 1:
                raise RecountError("Продажа %d изменилась во время пересчёта: ничего не записано, откройте предпросмотр заново." % x["id"])
            changed.append(x)
        from . import finance_dds
        dds = finance_dds.refresh(conn, now)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    store.write_audit(conn, now, author, "sales_terms_recount", {
        "rule": "бренд со скидкой (наценка в «Брендах и наценках»): условие поставщика не прибавляется; бренд без условия: + общий ЕЖ",
        "since": START, "general_since": calc_terms.general_first_day(conn),
        "rows": [{"id": x["id"], "заказ": x["order"], "было": x["was"]["margin"], "станет": x["will"]["margin"]} for x in changed],
        "было": found["was"], "станет": found["will"]})
    return {"changed": len(changed), "diff": found["diff"], "dds": (dds or {}).get("changed", 0)}
