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
        # «было»/«станет» — the profit (the page of the journal); was/will — the whole money of the row, for «Отменить пересчёт»
        "rows": [{"id": x["id"], "заказ": x["order"], "было": x["was"]["margin"], "станет": x["will"]["margin"],
                  "was": dict(x["was"]), "will": dict(x["will"])} for x in changed],
        "было": found["was"], "станет": found["will"]})
    return {"changed": len(changed), "diff": found["diff"], "dds": (dds or {}).get("changed", 0)}


# ---- «Отменить пересчёт» (2026-12-25) ----------------------------------------------------------------------------------------------------
# The sales of one recount (its journal record) go back to the money they had before it. A row goes back only when the sale is still
# exactly as the recount left it, not reversed and not in a closed period. A record written before 2026-12-25 has the profit only
# («было»/«станет»): only its rows of the general ЕЖ (no bonus, no term of its own) go back — their purchase and bonus did not change, the
# ЕЖ goes down by the same roubles the profit went up — only a record of the general ЕЖ (its «general_since») and a sale whose ЕЖ is still the
# general ЕЖ of its day. Each recount is undone once (the journal «sales_terms_recount_undo» with its id).

UNDO_ACTION = "sales_terms_recount_undo"
MONEY = ("cost", "bonus", "monthly", "margin")


def _record(conn, audit_id) -> dict:
    if audit_id in (None, ""):
        row = conn.execute("SELECT id, at, author, detail FROM audit WHERE action = 'sales_terms_recount' ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            raise RecountError("Пересчётов ещё не было: отменять нечего.")
    else:
        try:
            audit_id = int(audit_id)
        except (TypeError, ValueError):
            raise RecountError("Такого пересчёта нет в журнале.")
        row = conn.execute("SELECT id, at, author, detail FROM audit WHERE id = ? AND action = 'sales_terms_recount'", (audit_id,)).fetchone()
        if not row:
            raise RecountError("Такого пересчёта нет в журнале.")
    try:
        detail = json.loads(row[3] or "{}")
    except ValueError:
        detail = {}
    return {"id": row[0], "at": row[1], "author": row[2], "detail": detail if isinstance(detail, dict) else {}}


def _undone_ids(conn) -> set:
    out = set()
    for (detail,) in conn.execute("SELECT detail FROM audit WHERE action = ?", (UNDO_ACTION,)):
        try:
            out.add(int(json.loads(detail or "{}").get("audit_id")))
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def _full(row: dict) -> bool:
    return all(isinstance(row.get(k), dict) and all(m in row[k] for m in MONEY) for k in ("was", "will"))


def recounts(conn, limit: int = 5) -> List[dict]:
    """The last recounts of the journal, newest first: [{"id", "at", "author", "count", "diff", "undone", "full"}]."""
    undone = _undone_ids(conn)
    out = []
    for aid, at, who, detail in conn.execute(
            "SELECT id, at, author, detail FROM audit WHERE action = 'sales_terms_recount' ORDER BY id DESC LIMIT ?", (limit,)).fetchall():
        try:
            d = json.loads(detail or "{}")
        except ValueError:
            d = {}
        rows = d.get("rows") or []
        try:
            diff = round(float(d.get("станет") or 0) - float(d.get("было") or 0), 2)
        except (TypeError, ValueError):
            diff = 0.0
        out.append({"id": aid, "at": at, "author": who, "count": len(rows), "diff": diff, "undone": aid in undone,
                    "full": bool(rows) and all(_full(r) for r in rows if isinstance(r, dict))})
    return out


def _near(a, b) -> bool:
    return abs(float(a) - float(b)) < EPS


def undo_plan(conn, audit_id=None) -> dict:
    """«Было → станет» of undoing the recount `audit_id` (None: the last one). Reading only.
    {"audit_id", "at", "author", "rows": [{"id", "day", "order", "name", "pieces", "was" (now), "will" (before the recount), "diff"}],
    "skipped": [{"id", "order", "name", "reason"}], "was", "will", "diff" (the profit), "token"}."""
    rec = _record(conn, audit_id)
    if rec["id"] in _undone_ids(conn):
        raise RecountError("Этот пересчёт уже отменён: повторно отменить нельзя.")
    pricing = calc_terms.pricing_of(conn)
    terms = calc_terms.list_terms(conn)
    days = None
    rows, skipped = [], []
    for r in rec["detail"].get("rows") or []:
        if not isinstance(r, dict):
            continue
        try:
            sid = int(r.get("id"))
        except (TypeError, ValueError):
            continue
        order = r.get("заказ") or "вручную"
        sale = conn.execute(
            "SELECT day, name, brand_key, season, diameter, pieces, price_total, cost_total, bonus_total, monthly_total, margin_total,"
            " reversed_at FROM sale WHERE id = ?", (sid,)).fetchone()
        if not sale:
            skipped.append({"id": sid, "order": order, "name": "", "reason": "продажи больше нет"})
            continue
        day, name, brand, season, diameter, pieces, price, cost, bonus, monthly, margin, reversed_at = sale
        now_money = {"cost": round(float(cost), 2), "bonus": round(float(bonus), 2), "monthly": round(float(monthly), 2),
                     "margin": round(float(margin), 2)}

        def skip(reason):
            skipped.append({"id": sid, "order": order, "name": name, "reason": reason})

        if reversed_at:
            skip("продажа сторнирована")
            continue
        if _closed(conn, day):
            skip("закрытый период")
            continue
        if _full(r):
            if not all(_near(now_money[m], r["will"][m]) for m in MONEY):
                skip("изменилась после пересчёта")
                continue
            target = {m: round(float(r["was"][m]), 2) for m in MONEY}
        else:
            try:
                was_m, will_m = float(r["было"]), float(r["станет"])
            except (KeyError, TypeError, ValueError):
                skip("нет полных данных в журнале")
                continue
            if "general_since" not in rec["detail"]:      # a recount before the general ЕЖ (2026-12-03): it changed the purchase and the bonus
                skip("нет полных данных в журнале")
                continue
            if not _near(now_money["margin"], will_m):
                skip("изменилась после пересчёта")
                continue
            if days is None:
                days = _order_days(conn)
            terms_day = days.get(sid) or day
            general = calc_terms.general_on(pricing, terms_day)
            if (abs(float(bonus)) >= EPS or calc_terms.pick(terms, brand, season, diameter, terms_day) is not None or general is None
                    or abs(float(monthly) - round(float(price) * general / 100.0, 2)) > 0.01 + 1e-9):   # not the general ЕЖ the recount wrote
                skip("нет полных данных в журнале")
                continue
            back_monthly = round(float(monthly) - (will_m - was_m), 2)
            if back_monthly < -EPS:
                skip("нет полных данных в журнале")
                continue
            target = {"cost": now_money["cost"], "bonus": now_money["bonus"], "monthly": max(back_monthly, 0.0), "margin": round(was_m, 2)}
        if all(_near(now_money[m], target[m]) for m in MONEY):
            continue
        rows.append({"id": sid, "day": day, "order": order, "name": name, "pieces": pieces, "was": now_money, "will": target,
                     "diff": round(target["margin"] - now_money["margin"], 2)})
    was, will = round(sum(x["was"]["margin"] for x in rows), 2), round(sum(x["will"]["margin"] for x in rows), 2)
    token = hashlib.sha256(json.dumps([rec["id"]] + [(x["id"], x["was"], x["will"]) for x in rows], sort_keys=True).encode()).hexdigest()[:16]
    return {"audit_id": rec["id"], "at": rec["at"], "author": rec["author"], "rows": rows, "skipped": skipped, "was": was, "will": will,
            "diff": round(will - was, 2), "token": token}


def undo_apply(conn, audit_id, token: str, now: str, author: str) -> dict:
    """Undoes the recount `audit_id` — only the list of `undo_plan` the person saw (its token); all or nothing. {"changed", "diff",
    "skipped", "dds"}."""
    found = undo_plan(conn, audit_id)
    if not found["rows"]:
        raise RecountError("Отменять нечего: ни одна продажа этого пересчёта не может вернуться (причины — в списке).")
    if not token or token != found["token"]:
        raise RecountError("Список продаж изменился после предпросмотра: ничего не записано. Откройте предпросмотр заново и проверьте.")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if found["audit_id"] in _undone_ids(conn):
            raise RecountError("Этот пересчёт уже отменён: повторно отменить нельзя.")
        for x in found["rows"]:
            cur = conn.execute(
                "UPDATE sale SET cost_total = ?, bonus_total = ?, monthly_total = ?, margin_total = ? WHERE id = ? AND reversed_at IS NULL"
                " AND ABS(cost_total - ?) < ? AND ABS(bonus_total - ?) < ? AND ABS(monthly_total - ?) < ? AND ABS(margin_total - ?) < ?",
                (x["will"]["cost"], x["will"]["bonus"], x["will"]["monthly"], x["will"]["margin"], x["id"], x["was"]["cost"], EPS,
                 x["was"]["bonus"], EPS, x["was"]["monthly"], EPS, x["was"]["margin"], EPS))
            if cur.rowcount != 1:
                raise RecountError("Продажа %d изменилась во время отмены: ничего не записано, откройте предпросмотр заново." % x["id"])
        from . import finance_dds
        dds = finance_dds.refresh(conn, now)
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, store.actor(author), UNDO_ACTION, json.dumps({
            "audit_id": found["audit_id"], "recount_at": found["at"],
            "rows": [{"id": x["id"], "заказ": x["order"], "было": x["was"]["margin"], "станет": x["will"]["margin"],
                      "was": x["was"], "will": x["will"]} for x in found["rows"]],
            "skipped": [{"id": s["id"], "причина": s["reason"]} for s in found["skipped"]],
            "было": found["was"], "станет": found["will"]}, ensure_ascii=False)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"changed": len(found["rows"]), "diff": found["diff"], "skipped": len(found["skipped"]), "dds": (dds or {}).get("changed", 0)}
