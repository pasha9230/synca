"""Взаиморасчёты с точками (ТЗ 91, 92, 95): what the office owes each point — the fee of an issued order, the bonuses of the clients it
handed over and of the tyres it sold from «На ОТХ», the KPI premiums — item by item, from order_report.build (the one count of the report,
the analytics and the point's page), and what the office already paid («Рассчитан»).

Only an account: nothing is paid here, no money moves. An item is «order:<id>» (all a point gets for one order) or «kpi:<YYYY-MM>:<n>»
(a premium) or «adj:<id>» (a correction of the office, ± with a reason). «Рассчитан» (point_paid) is set by the office with the money
right: each press is a payment row of the item's due sum — the sum now less what was paid. An item whose sum grew after it was paid owes a
«доплата»; one whose sum fell (a reversed sale) shows «переплата / к удержанию», and «Рассчитан» on it records the hold-back (a negative
row); a paid item gone from the report stays with the sum 0. «Отменить расчёт» cancels the payments of an item (kept, marked). The paid
item leaves the point's active debt and stays in the report, the CRM and the journal. «Вычли с кассы и получили бонусы» of a point is a request (point_paid_request + a task to the admin):
the point's sum stays until the office presses «Рассчитан» (the lane's choice for the owner's open question of ТЗ 95: the office checks
the cash first). The ledger starts at LEDGER_FROM: the earlier months were settled before the panel kept it."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import form_once, order_report, orders, store

LEDGER_FROM = "2026-10-23"           # the first day the ledger keeps: the points were settled up to 2026-10-22 (the owner 2026-11-26)
STATUSES = {"unpaid": "Не рассчитан", "paid": "Рассчитан", "extra": "Доплата", "over": "Переплата / к удержанию", "cash": "Снято с кассы"}
REQUEST_TASK = "Точка «%s»: вычли с кассы и получили бонусы %s — проверить кассу и отметить «Рассчитан»"


class PayoutError(ValueError):
    """A refused action; the text is for the person."""


def _money(value: float) -> str:
    whole = "{:,.2f}".format(round(value, 2)).replace(",", " ").replace(".00", "").replace(".", ",")
    return whole + " ₽"


def paid_items(conn, point_ids: Optional[Iterable[int]] = None) -> Dict[Tuple[int, str], dict]:
    """(point, item) → {amount (all its payments not cancelled), day (of the first), paid_at, author (of the last), count, ids} of «Рассчитан»."""
    query, args = "SELECT id, point_id, item, amount, day, paid_at, author FROM point_paid WHERE cancelled_at IS NULL", []
    if point_ids is not None:
        ids = sorted({int(i) for i in point_ids})
        if not ids:
            return {}
        query += " AND point_id IN (%s)" % ",".join("?" * len(ids))
        args = ids
    out: Dict[Tuple[int, str], dict] = {}
    for row_id, pid, item, amount, day, paid_at, author in conn.execute(query + " ORDER BY id", args):
        got = out.setdefault((pid, item), {"amount": 0.0, "day": day, "count": 0, "ids": []})
        got["amount"] = round(got["amount"] + amount, 2)
        got["paid_at"], got["author"] = paid_at, author
        got["count"] += 1
        got["ids"].append(row_id)
    return out


def _status(total: float, paid: Optional[dict]) -> Tuple[float, str]:
    due = round(total - (paid["amount"] if paid else 0.0), 2)
    if not paid:
        return due, "unpaid"
    return due, "paid" if due == 0 else "extra" if due > 0 else "over"


def _parts(item: str) -> dict:
    """The kind, the order, the month and the cycle of an item by its name."""
    bits = item.split(":")
    if bits[0] == "kpi" and len(bits) == 3:
        return {"kind": "kpi", "order": None, "month": bits[1], "cycle": int(bits[2]) if bits[2].isdigit() else 0}
    if bits[0] == "adj":
        return {"kind": "adj", "order": None, "month": "", "cycle": 0}
    if bits[0] == "cash":                                      # «Сняли с кассы» of the point (point_cash): a payment, no accrual
        return {"kind": "cash", "order": None, "month": "", "cycle": 0}
    return {"kind": "order", "order": int(bits[1]) if len(bits) > 1 and bits[1].isdigit() else None, "month": "", "cycle": 0}


def adjustments(conn, point_id: Optional[int] = None) -> List[dict]:
    query, args = "SELECT id, point_id, day, amount, reason, at, author FROM point_adjust", ()
    if point_id is not None:
        query, args = query + " WHERE point_id = ?", (int(point_id),)
    return [dict(zip(("id", "point_id", "day", "amount", "reason", "at", "author"), r)) for r in conn.execute(query + " ORDER BY id", args)]


def items(conn, start: str, end: str, point_id: Optional[int] = None, report: Optional[dict] = None) -> List[dict]:
    """Every item the points get for start..end by its day (one point with `point_id`), oldest first: {point_id, point, item, kind («order»,
    «kpi», «adj» — a correction of the office), order, day, issue, handoff, handoff_pieces, oth, oth_pieces, kpi, adj, reason, total (the
    sum now), paid_sum, due (total − paid_sum), status (STATUSES), paid (the payments or None), month, cycle}. `report`: order_report.build
    of a period that holds start..end (one count per screen). A paid item no longer in the report (its sale reversed) is kept with the sum
    0: its payment is «к удержанию». Only the points of the panel."""
    report = report if report is not None else order_report.build(conn, start, end)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    wanted = [k for k in set(report["payouts"]) | set(report["kpi"]["premiums"])
              if k[0] == "id" and k[1] in names and (point_id is None or k[1] == int(point_id))]
    paid = paid_items(conn, None if point_id is None else [point_id])
    has_cash = any(k[1].startswith("cash:") for k in paid)        # «Сняли с кассы» (point_cash): their comments
    cash_notes = {"cash:%d" % r[0]: r[1] for r in conn.execute("SELECT id, comment FROM point_cash")} if has_cash else {}
    out, seen = [], set()
    counted = set()                                           # every item of the count, whatever its day: «still in the report»
    for key in wanted:
        counted |= {(key[1], e["item"]) for e in report["payouts"].get(key, []) if e["item"]}     # «order:N»
        counted |= {(key[1], p["item"]) for p in report["kpi"]["premiums"].get(key, [])}

    from . import import_link
    found_repeats = import_link.repeats(conn)
    in_import = found_repeats["fees"]                      # the orders the checked import paid the points for (import_link)
    in_import_part = set(found_repeats.get("taken", {}))  # the orders with tyres taken from «На ОТХ» of such an order

    def add(pid: int, item: str, day: str, total: float, **parts) -> None:
        seen.add((pid, item))
        mark = paid.get((pid, item))
        if not total and mark and _parts(item)["order"] in in_import:
            # the owner 2026-12-24 «списать»: paid in the checked import and once more in the panel — not owed, not held back either
            return
        if not total and not mark and not parts.get("fixed"):          # a sum the office set to 0 stays in sight: it can be taken back
            return
        due, status = _status(total, mark)
        if mark and due < 0 and _parts(item)["order"] in (set(in_import) | in_import_part):
            due, status = 0.0, "paid"                          # «списать» (2026-12-24): the part paid in the import is not held back
        entry = dict(point_id=pid, point=names[pid], item=item, day=day, total=round(total, 2), paid_sum=mark["amount"] if mark else 0.0,
                     due=due, status=status, status_name=STATUSES[status], paid=mark, issue=0.0, handoff=0.0, handoff_pieces=0, oth=0.0,
                     oth_pieces=0, kpi=0.0, adj=0.0, reason="", issue_pieces=0, arrived=False, fixed={}, counted={})
        entry.update(_parts(item))
        entry.update(parts)
        if entry["kind"] == "cash":                            # the money the point took itself: «Снято с кассы» until a settle nets it
            entry["status"] = "cash" if due else "paid"
            entry["status_name"] = STATUSES[entry["status"]]
            entry["reason"] = cash_notes.get(item, "")
        out.append(entry)

    for key in wanted:
        pid = key[1]
        for e in report["payouts"].get(key, []):
            if e["item"] and start <= e["day"] <= end:
                add(pid, e["item"], e["day"], e["issue"] + e["handoff"] + e["oth"], issue=e["issue"],
                    issue_pieces=e.get("issue_pieces", 0), handoff=e["handoff"], handoff_pieces=e.get("handoff_pieces", 0), oth=e["oth"],
                    oth_pieces=e["oth_pieces"], arrived=bool(e.get("arrived")), fixed=e.get("fixed") or {}, counted=e.get("counted") or {})
        for p in report["kpi"]["premiums"].get(key, []):
            if start <= p["day"] <= end:
                add(pid, p["item"], p["day"], p["fee"], kpi=p["fee"], fixed=p.get("fixed") or {}, counted=p.get("counted") or {})
    for key, found in report.get("adjust", {}).items():      # the corrections of the count (order_report.build), the sums set by the office
        if key[0] != "id" or key[1] not in names or (point_id is not None and key[1] != int(point_id)):
            continue
        for a in found:
            if start <= a["day"] <= end:
                add(key[1], a["item"], a["day"], a["adj"], adj=a["adj"], reason=a["reason"], fixed=a.get("fixed") or {},
                    counted=a.get("counted") or {})
    for (pid, item), mark in paid.items():                    # paid, and gone from the count since: the payment is not lost
        if (pid, item) not in seen and (pid, item) not in counted and not item.startswith("adj:") and pid in names \
                and start <= mark["day"] <= end:
            add(pid, item, mark["day"], 0.0)
    out.sort(key=lambda e: (e["day"], e["point"], e["order"] or 0, e["item"]))
    return out


def balance(conn, point_id: int, today: str, report: Optional[dict] = None) -> dict:
    """The point's account on `today` since LEDGER_FROM (ТЗ 91): {issue, bonus, kpi — of the items not paid yet; adj — the corrections not
    paid yet; extra — the «доплаты»; over — «переплата / к удержанию» (≤ 0); cash — «Сняли с кассы» not netted by a settle yet (≤ 0); due —
    what is owed (hold-backs aside); total — due + over + cash, what the office owes now (below 0: the point's debt, covered by the next
    accruals); count, items — the items with something owed}."""
    found = [e for e in items(conn, LEDGER_FROM, today, point_id, report) if e["due"]]
    unpaid = [e for e in found if e["status"] == "unpaid"]
    out = {"issue": round(sum(e["issue"] for e in unpaid), 2), "bonus": round(sum(e["handoff"] + e["oth"] for e in unpaid), 2),
           "kpi": round(sum(e["kpi"] for e in unpaid), 2), "adj": round(sum(e["adj"] for e in unpaid), 2),
           "extra": round(sum(e["due"] for e in found if e["status"] == "extra"), 2),
           "over": round(sum(e["due"] for e in found if e["status"] == "over"), 2),
           "cash": round(sum(e["due"] for e in found if e["status"] == "cash"), 2), "count": len([e for e in found if e["due"] > 0]),
           "items": [e["item"] for e in found if e["due"] > 0]}
    out["due"] = round(sum(e["due"] for e in found if e["due"] > 0), 2)
    out["total"] = round(sum(e["due"] for e in found), 2)                  # the corrections and the hold-backs counted
    return out


def ledger_report(conn, start: str, end: str, today: str) -> dict:
    """The one count of the ledger's screens and of «Рассчитан»: from LEDGER_FROM (or `start`, if earlier) to `today` (or `end`, if later),
    so an order sold in parts keeps its whole sum and its day whatever the period shown."""
    return order_report.build(conn, min(start, LEDGER_FROM), max(end, today))


def net_cash(entries: List[dict]) -> List[dict]:
    """The items of one «Рассчитан» / «Закрыть расчёт» with «Сняли с кассы» counted only against what the point is owed in it (the owner
    2026-12-08: the debt of a point is covered by its accruals, never written off by a settle): per point, the withdrawals (oldest first)
    take at most the sum of the other items picked; the rest of a withdrawal stays owed back (its item keeps a smaller «Снято с кассы»).
    A withdrawal with nothing to net is left out."""
    room: Dict[int, float] = {}
    for e in entries:
        if e["kind"] != "cash":
            room[e["point_id"]] = round(room.get(e["point_id"], 0.0) + e["due"], 2)
    room = {k: max(0.0, v) for k, v in room.items()}
    out = []
    for e in sorted(entries, key=lambda e: (e["kind"] != "cash", e["day"], e["item"])) if any(e["kind"] == "cash" for e in entries) else entries:
        if e["kind"] == "cash" and e["due"] < 0:
            take = round(min(-e["due"], room.get(e["point_id"], 0.0)), 2)
            if take <= 0:
                continue
            room[e["point_id"]] = round(room[e["point_id"]] - take, 2)
            e = dict(e, due=-take)
        out.append(e)
    if len(out) != len(entries) or any(e["kind"] == "cash" for e in entries):
        out.sort(key=lambda e: (e["day"], e["point"], e["order"] or 0, e["item"]))
    return out


def cash_base_ids(conn) -> set:
    """The point_paid rows that are withdrawals themselves («Сняли с кассы»), not a settle of them."""
    return {r[0] for r in conn.execute("SELECT paid_id FROM point_cash WHERE paid_id IS NOT NULL")}


def _paid_row(conn, row_id: int) -> float:
    row = conn.execute("SELECT amount FROM point_paid WHERE id = ? AND cancelled_at IS NULL", (int(row_id),)).fetchone()
    return round(row[0], 2) if row else 0.0


def _paid_now(conn, point_id: int, item: str) -> float:
    row = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM point_paid WHERE point_id = ? AND item = ? AND cancelled_at IS NULL",
                       (int(point_id), item)).fetchone()
    return round(row[0], 2)


def settle(conn, chosen: Iterable[Tuple[int, str]], start: str, end: str, now: str, author: str, expect: Optional[float] = None,
           today: Optional[str] = None) -> dict:
    """«Рассчитан» of the chosen (point, item) of start..end: each gets a payment row of its due sum now (counted again here, never taken from
    the form, by the count of the page: ledger_report): the whole sum, a «доплата», or a hold-back of an overpayment (< 0). `expect`: the sum
    the person confirmed — another sum now refuses it all (the window asks again). One write at a time (BEGIN IMMEDIATE): the sums are
    counted inside it, and an item whose payments changed since they were read is refused (two presses never pay twice). The order's
    journal and the audit get it. Returns {count, amount}."""
    chosen = {(int(p), str(i)) for p, i in chosen}
    if not chosen:
        raise PayoutError("Отметьте, что рассчитано.")
    _refuse_closed(conn, now[:10], "выплата точке", now[:10])
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        known = {(e["point_id"], e["item"]): e for e in items(conn, start, end, report=ledger_report(conn, start, end, today or now[:10]))}
        picked = net_cash([known[k] for k in sorted(chosen) if k in known and known[k]["due"]])
        if not picked:
            raise PayoutError("Нечего отмечать: эти позиции уже рассчитаны или не входят в период.")
        amount = round(sum(e["due"] for e in picked), 2)
        if expect is not None and round(float(expect), 2) != amount:
            raise PayoutError("Сумма изменилась: было %s, сейчас %s. Проверьте и подтвердите ещё раз." % (_money(float(expect)), _money(amount)))
        for e in picked:
            if _paid_now(conn, e["point_id"], e["item"]) != round(e["paid_sum"], 2):
                raise PayoutError("Эту позицию только что рассчитали: обновите страницу.")
        result = _write_settle(conn, picked, amount, now, author)
    except Exception:
        conn.rollback()
        raise
    return result


def _write_settle(conn, picked: List[dict], amount: float, now: str, author: str, ids: Optional[List[int]] = None) -> dict:
    """The payment rows of the picked items (`ids` gets their ids: «Закрыть расчёт по дату» keeps them to cancel them later)."""
    by_point: Dict[str, List[str]] = {}
    for e in picked:
        row_id = conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?,?,?,?,?,?)",
                              (e["point_id"], e["item"], e["due"], e["day"], now, author)).lastrowid
        if ids is not None:
            ids.append(row_id)
        by_point.setdefault(e["point"], []).append(e["item"])
        if e["order"]:
            if e["due"] < 0:
                text = "Удержано с точки «%s»: %s (переплата: сумма за заказ уменьшилась после расчёта)" % (e["point"], _money(-e["due"]))
            else:
                text = "Рассчитано с точкой «%s»: %s (%s)" % (e["point"], _money(e["due"]),
                                                              "доплата за заказ" if e["status"] == "extra" else "выплата точке за заказ")
            orders.add_event(conn, e["order"], now, author, "field", text)
    store.write_audit(conn, now, author, "point_paid", {"count": len(picked), "amount": amount, "items": by_point})
    return {"count": len(picked), "amount": amount}


def unsettle(conn, point_id: int, item: str, now: str, author: str) -> float:
    """«Отменить расчёт» (the owner 2026-11-25): every payment of the item is cancelled (kept, marked), the item is owed again; the order's
    journal and the audit get it. Returns the sum cancelled."""
    mark = paid_items(conn, [point_id]).get((int(point_id), str(item)))
    if not mark:
        raise PayoutError("Эта позиция не рассчитана.")
    if _parts(str(item))["kind"] == "cash":            # the withdrawal itself is cancelled by «Отменить снятие» (a reason); here only its settle
        num = str(item).split(":")[1]
        base = conn.execute("SELECT paid_id FROM point_cash WHERE id = ?", (int(num),)).fetchone() if num.isascii() and num.isdigit() else None
        rest = [i for i in mark["ids"] if not base or i != base[0]]
        if not rest:
            raise PayoutError("Снятие с кассы отменяется кнопкой «Отменить снятие» (вкладка «Снятия с кассы»), с причиной.")
        amount = round(mark["amount"] - (_paid_row(conn, base[0]) if base else 0.0), 2)
        mark = dict(mark, ids=rest, amount=amount)
    for (paid_day,) in conn.execute("SELECT DISTINCT substr(paid_at, 1, 10) FROM point_paid WHERE id IN (%s) ORDER BY 1"
                                    % ",".join("?" * len(mark["ids"])), mark["ids"]).fetchall():
        _refuse_closed(conn, paid_day, "отмена расчёта (выплаты точке)", now[:10])
    conn.execute("UPDATE point_paid SET cancelled_at = ?, cancelled_by = ? WHERE id IN (%s)" % ",".join("?" * len(mark["ids"])),
                 [now, author] + mark["ids"])
    name = conn.execute("SELECT name FROM point WHERE id = ?", (int(point_id),)).fetchone()
    order_id = _parts(str(item))["order"]
    if order_id:
        orders.add_event(conn, order_id, now, author, "field", "Расчёт с точкой «%s» отменён: %s снова к выплате" % (
            name[0] if name else point_id, _money(mark["amount"])))
    store.write_audit(conn, now, author, "point_paid_cancel", {"point": int(point_id), "item": str(item), "amount": mark["amount"]})
    return mark["amount"]


def unsettle_many(conn, chosen: Iterable[Tuple[int, str]], now: str, author: str) -> dict:
    """«Вернуть в долг» of the chosen items (a row, the rows checked, a whole point): the payments of each paid one are cancelled (unsettle);
    the items not paid are skipped. Returns {count, amount}."""
    count, amount = 0, 0.0
    paid = paid_items(conn)
    base = cash_base_ids(conn)                         # «Сняли с кассы» itself is not a settle: never «returned to the debt» here
    paid = {k: v for k, v in paid.items() if any(i not in base for i in v["ids"])}
    picked = [k for k in sorted({(int(p), str(i)) for p, i in chosen}) if k in paid]
    ids = [i for k in picked for i in paid[k]["ids"] if i not in base]
    for chunk in range(0, len(ids), 500):                 # a payment of a closed period refuses it all, before anything changes
        part = ids[chunk:chunk + 500]
        for (paid_day,) in conn.execute("SELECT DISTINCT substr(paid_at, 1, 10) FROM point_paid WHERE id IN (%s) ORDER BY 1"
                                        % ",".join("?" * len(part)), part).fetchall():
            _refuse_closed(conn, paid_day, "отмена расчёта (выплаты точке)", now[:10])
    for point_id, item in sorted({(int(p), str(i)) for p, i in chosen}):
        if (point_id, item) in paid:
            amount = round(amount + unsettle(conn, point_id, item, now, author), 2)
            count += 1
    if not count:
        raise PayoutError("Среди отмеченного нет рассчитанных позиций.")
    return {"count": count, "amount": amount}


PARTS_OF = {"order": ("issue", "handoff", "oth"), "kpi": ("kpi",), "adj": ("adj",)}


def _item_parts(item: str) -> tuple:
    return PARTS_OF[_parts(item)["kind"]]


def _existing_parts(entry: dict) -> set:
    """The articles an item really has in the count of its point: a sum counted (or set before), the tyres of the issue, a handed client, a
    sale from «На ОТХ»."""
    found = set(entry.get("fixed") or {}) | {p for p, v in (entry.get("counted") or {}).items() if v}
    for part in ("issue", "handoff", "oth", "kpi", "adj"):
        if entry.get(part):
            found.add(part)
    if entry.get("issue_pieces") or entry.get("arrived"):
        found.add("issue")
    if entry.get("handoff_pieces"):
        found.add("handoff")
    if entry.get("oth_pieces"):
        found.add("oth")
    return found


def fix_items(conn, chosen: Iterable[Tuple[int, str]], part: str, amount: float, reason: str, now: str, author: str,
              start: str = LEDGER_FROM, end: str = "2099-12-31", today: Optional[str] = None) -> int:
    """The office sets the sum of an article of the chosen items (the owner 2026-11-25: «корректировать сумму», штучно и массово) with a
    reason: `part` — an article of order_report.FIX_PARTS, or "all" with amount 0 — «Отменить начисление» (every article of each item is 0).
    The count everywhere (the report, the analytics, the ledger, the point's page) takes the sum set; the counted one stays (taken back by
    unfix_items). A paid item then owes a «доплата» or a hold-back. The order's journal and the audit get it. Returns the items changed."""
    reason = " ".join(str(reason or "").split())[:ADJUST_REASON_MAX]
    if not reason:
        raise PayoutError("Напишите причину.")
    amount = round(float(amount), 2)
    if amount != amount or abs(amount) > 1000000:
        raise PayoutError("Сумма: не больше 1 000 000 ₽.")
    if part != "all" and part not in order_report.FIX_PARTS:
        raise PayoutError("Выберите статью.")
    if part == "all" and amount:
        raise PayoutError("Отменить начисление можно только суммой 0.")
    if amount < 0 and part != "adj":
        raise PayoutError("Минус — только в «Корректировке» (удержание с причиной); у статей начисления сумма от 0.")
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    today = today or now[:10]
    known = {(e["point_id"], e["item"]): e for e in items(conn, start, end, report=ledger_report(conn, start, end, today))}
    done = 0
    for point_id, item in sorted({(int(p), str(i)) for p, i in chosen}):
        if point_id not in names or _parts(item)["kind"] not in PARTS_OF:
            continue
        entry = known.get((point_id, item))
        if entry is None:
            raise PayoutError("Позиции «%s» нет в расчёте точки «%s» за период." % (item, names[point_id]))
        if entry["kind"] == "adj":                     # a correction of a closed period of «Раздел прибыли» never changes (2026-12-01)
            _check_open_day(conn, entry["day"], today, "Изменение корректировки")
        else:                                          # nor a sum of an order or a KPI counted in it (the audit 2026-12-04)
            _refuse_closed(conn, entry["day"], "изменение начисления точке", today)
        has = _existing_parts(entry)
        parts = [p for p in _item_parts(item) if p in has] if part == "all" else [part]
        if part != "all" and part not in has:
            raise PayoutError("У позиции «%s» точки «%s» нет статьи «%s»." % (item, names[point_id], order_report.FIX_PARTS[part]))
        if not parts:
            continue
        for p in parts:
            conn.execute("INSERT INTO point_item_fix (point_id, item, part, amount, reason, at, author) VALUES (?,?,?,?,?,?,?)",
                         (point_id, item, p, amount, reason, now, author))
        order_id = _parts(item)["order"]
        if order_id:
            text = ("Начисление точке «%s» за заказ отменено офисом: %s" % (names[point_id], reason) if part == "all" else
                    "Начисление точке «%s» (%s) изменено офисом: %s — %s" % (names[point_id], order_report.FIX_PARTS[part], _money(amount), reason))
            orders.add_event(conn, order_id, now, author, "field", text)
        store.write_audit(conn, now, author, "point_item_fix", {"point": point_id, "item": item, "part": part, "amount": amount, "reason": reason})
        done += 1
    if not done:
        raise PayoutError("Отметьте позиции.")
    return done


def unfix_items(conn, chosen: Iterable[Tuple[int, str]], now: str, author: str) -> int:
    """«Вернуть по расчёту»: the sums the office set for the chosen items are taken back (kept, marked); the counted sums count again."""
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    done = 0
    chosen = sorted({(int(p), str(i)) for p, i in chosen})
    fixed = {k for k in chosen if not k[1].startswith("adj:") and conn.execute(
        "SELECT 1 FROM point_item_fix WHERE point_id = ? AND item = ? AND undone_at IS NULL", k).fetchone()}
    if fixed:                                          # a sum of a closed period stays as set (the audit 2026-12-04)
        known = {(e["point_id"], e["item"]): e["day"] for e in items(conn, LEDGER_FROM, "2099-12-31",
                                                                     report=ledger_report(conn, LEDGER_FROM, "2099-12-31", now[:10]))}
        for k in sorted(fixed):
            if k in known:
                _refuse_closed(conn, known[k], "возврат начисления точке по расчёту", now[:10])
    for point_id, item in chosen:
        bits = item.split(":")
        if bits[0] == "adj" and len(bits) == 2 and bits[1].isascii() and bits[1].isdigit():     # a closed period: the correction stays
            row = conn.execute("SELECT day FROM point_adjust WHERE id = ?", (int(bits[1]),)).fetchone()
            if row and conn.execute("SELECT 1 FROM point_item_fix WHERE point_id = ? AND item = ? AND undone_at IS NULL",
                                    (point_id, item)).fetchone():
                _check_open_day(conn, row[0], now[:10], "Возврат корректировки")
        cur = conn.execute("UPDATE point_item_fix SET undone_at = ?, undone_by = ? WHERE point_id = ? AND item = ? AND undone_at IS NULL",
                           (now, author, point_id, item))
        if not cur.rowcount:
            continue
        order_id = _parts(item)["order"]
        if order_id:
            orders.add_event(conn, order_id, now, author, "field", "Начисление точке «%s» снова по расчёту (правка офиса снята)" % names.get(point_id, point_id))
        store.write_audit(conn, now, author, "point_item_fix_undone", {"point": point_id, "item": item})
        done += 1
    if not done:
        raise PayoutError("Среди отмеченного нет позиций, изменённых вручную.")
    return done


ADJUST_REASON_MAX = 300


ADJUST_PIECES_MAX = 10000
COUNTED = "по ручному подсчёту %d шт."           # the start of the reason of a correction by the count (the journal, the ledger, the point)


class ClosedPeriod(PayoutError):
    """A correction dated in a closed period of «Раздел прибыли» (the owner 2026-12-01: refused, «отнести к следующему периоду»):
    `next_day` — the first open day after it (None: none up to today)."""

    def __init__(self, text: str, next_day: Optional[str]):
        super().__init__(text)
        self.next_day = next_day


FIX_LATER = "Исправьте «Корректировкой» точки на первый открытый день («Выплаты точкам» → «Корректировки»)."


def _refuse_closed(conn, day: str, what: str, today: Optional[str] = None) -> None:
    """finance.closed_text as a PayoutError: «Рассчитан», «Отменить расчёт», a sum set by the office in a closed period (the audit
    2026-12-04; the review of #135)."""
    from . import finance
    text = finance.closed_text(conn, day, what, today, FIX_LATER)
    if text:
        raise PayoutError(text)


def _check_open_day(conn, day: str, today: Optional[str] = None, what: str = "Корректировку") -> None:
    """A correction (or its cancel) dated in a closed period of the profit split is refused: the closed numbers never change; the next
    open day is offered."""
    from . import finance
    found = finance.closed_period(conn, day)
    if not found:
        return
    nxt = finance.next_open_day(conn, day, today)                         # the periods closed one after the other are skipped
    raise ClosedPeriod("Период раздела прибыли %s–%s закрыт: %s с датой %s записать нельзя. %s" % (
        ru_day(found["start"]), ru_day(found["end"]), what.lower(), ru_day(day),
        "Отнесите её к следующему периоду — дата %s." % ru_day(nxt) if nxt else "Открытого периода до сегодняшнего дня нет."), nxt)


def adjust(conn, point_id: int, amount: Optional[float], reason: str, day: str, now: str, author: str, pieces: Optional[int] = None,
           hold: bool = False, commit: bool = True) -> int:
    """«Корректировка» of what a point is paid (the owner 2026-11-25): a sum ± with a reason, on `day`; the counted sums stay as they are, the
    correction is an item of its own (owed until «Рассчитан»), shown to the point. Audited.
    `pieces` (the owner 2026-11-26, «по ручному подсчёту»): the tyres counted by hand — the sum is the point's fee of the issue for `day`
    a tyre × pieces (order_report.issue_fee: 75 ₽ a tyre), the reason starts with COUNTED; a sum typed too must be that sum.
    `hold` (the owner 2026-12-01, «Удержать»): the sum (typed or counted) is taken from the point — written below 0.
    A day before LEDGER_FROM (not in the ledger) or in a closed period of «Раздел прибыли» (ClosedPeriod) is refused.
    `commit` False: one of several (adjust_many), the caller commits all or none."""
    if not conn.execute("SELECT 1 FROM point WHERE id = ?", (int(point_id),)).fetchone():
        raise PayoutError("Такой точки нет.")
    if str(day) < LEDGER_FROM:
        raise PayoutError("Учёт ведётся с %s: дата корректировки не раньше." % ru_day(LEDGER_FROM))
    _check_open_day(conn, str(day), now[:10])
    reason = " ".join(str(reason or "").split())[:ADJUST_REASON_MAX]
    if not reason:
        raise PayoutError("Напишите причину корректировки.")
    if pieces is not None:
        if pieces != int(pieces) or not 1 <= int(pieces) <= ADJUST_PIECES_MAX:
            raise PayoutError("Количество по ручному подсчёту: целое число от 1 до %d шт." % ADJUST_PIECES_MAX)
        pieces = int(pieces)
        rates, by_point = order_report.list_rates(conn), order_report._by_point(order_report.list_point_rates(conn, point_id))
        fee, counted = order_report.issue_fee(rates, by_point, int(point_id), day, pieces)
        if not counted:                                                        # a day of the count once an order: no rate a tyre
            raise PayoutError("Количество по ручному подсчёту: в этот день выплата считалась за заказ, укажите сумму.")
        if amount is not None and float(amount) < 0 and not hold:
            raise PayoutError("Сумма без минуса: удержание — «Удержать».")
        if amount is not None and round(abs(float(amount)), 2) != fee:
            raise PayoutError("Укажите сумму или количество: по ставке %s × %d шт. = %s." % (_money(fee / pieces), pieces, _money(fee)))
        amount = fee
        reason = (COUNTED % pieces + ": " + reason)[:ADJUST_REASON_MAX]
    if amount is None:
        raise PayoutError("Корректировка: укажите сумму или количество шин.")
    amount = round(float(amount), 2)
    if not amount or abs(amount) > 1000000 or amount != amount:
        raise PayoutError("Корректировка: сумма не 0 и не больше 1 000 000 ₽.")
    if hold:
        amount = -abs(amount)
    adj_id = conn.execute("INSERT INTO point_adjust (point_id, day, amount, reason, at, author) VALUES (?,?,?,?,?,?)",
                          (int(point_id), day, amount, reason, now, author)).lastrowid
    detail = {"point": int(point_id), "amount": amount, "reason": reason, "day": day, "id": adj_id}
    if pieces is not None:
        detail["pieces"] = pieces
    store.write_audit(conn, now, author, "point_adjust", detail, commit=commit)
    return adj_id


# ---- «Корректировка» of the page, one form (the owner 2026-12-01: «упрости и сделай понятней») ----------------------------------------
# the points checked (one, several, all), «Начислить» or «Удержать», a sum or the tyres × the point's rate, the day, the period it is for
# (optional, in the reason), a short reason picked + its own text; a preview «было → станет» by point before anything is written.
REASONS = {"bonus": "Разовый бонус", "count": "Ручной подсчёт шин", "short": "Недостача / не приехало", "error": "Ошибка в расчёте",
           "other": "Другое"}
MODES = {"add": "Начислить", "hold": "Удержать"}
CANCELLED = "Корректировка отменена"         # the start of the reason of fix_items when a correction is cancelled (its sum is 0)


def adjust_reason(kind: str, text: str, period: Tuple[str, str] = ("", "")) -> str:
    """The reason of a correction: the short one picked («Разовый бонус»…) and the text typed («Другое»: the text alone, required), and
    «за ДД.ММ.ГГГГ–ДД.ММ.ГГГГ» of the period it is for, if one is given."""
    text = " ".join(str(text or "").split())
    kind = str(kind or "")
    if kind and kind not in REASONS:
        raise PayoutError("Причина выбрана неверно.")
    if kind in ("", "other") and not text:
        raise PayoutError("Напишите причину корректировки.")
    reason = text if kind in ("", "other") else REASONS[kind] + (": " + text if text else "")
    start, end = (str(period[0] or "")[:10], str(period[1] or "")[:10]) if period else ("", "")
    if start or end:
        try:
            start = date.fromisoformat(start or end).isoformat()
            end = date.fromisoformat(end or start).isoformat()
        except ValueError:
            raise PayoutError("Период корректировки: укажите даты.")
        if start > end:
            start, end = end, start
        reason += " (за %s)" % (ru_day(start) if start == end else "%s–%s" % (ru_day(start), ru_day(end)))
    return reason[:ADJUST_REASON_MAX]


def rates_on(conn, day: str, point_ids: Optional[Iterable[int]] = None) -> Dict[int, Optional[float]]:
    """Point → its fee of the issue a tyre on `day` (order_report.issue_fee, the rates of the settings, a point's own first); None — the day
    was counted once an order (no rate a tyre)."""
    rates = order_report.list_rates(conn)
    by_point = order_report._by_point(order_report.list_point_rates(conn))
    ids = [r[0] for r in conn.execute("SELECT id FROM point ORDER BY name")] if point_ids is None else [int(i) for i in point_ids]
    out: Dict[int, Optional[float]] = {}
    for pid in ids:
        fee, counted = order_report.issue_fee(rates, by_point, pid, day, 1)
        out[pid] = fee if counted else None
    return out


def adjust_plan(conn, point_ids: Iterable[int], mode: str, amount: Optional[float], pieces: Optional[int], day: str, reason: str,
                today: str, report: Optional[dict] = None) -> dict:
    """What «Корректировка» writes, point by point, nothing written: {day, mode, mode_name, reason, pieces, amount (typed, > 0, or None),
    points: [{point_id, point, rate, pieces, amount (signed: below 0 — «Удержать»), before (owed to the point now: balance().total), after}],
    total}. The sum: typed (the same to each point) or the tyres × the point's own rate of `day`. `reason`: adjust_reason. Refused: no
    point, a day not of the ledger or after today, a closed period (ClosedPeriod, its next open day offered)."""
    ids = sorted({int(p) for p in point_ids})
    if not ids:
        raise PayoutError("Отметьте точки.")
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    if set(ids) - set(names):
        raise PayoutError("Такой точки нет.")
    if mode not in MODES:
        raise PayoutError("Выберите: начислить или удержать.")
    try:
        day = date.fromisoformat(str(day or "")[:10]).isoformat()
    except ValueError:
        raise PayoutError("Укажите дату корректировки.")
    if day < LEDGER_FROM:
        raise PayoutError("Учёт ведётся с %s: дата корректировки не раньше." % ru_day(LEDGER_FROM))
    if day > today[:10]:
        raise PayoutError("Дата корректировки не может быть позже сегодняшней.")
    if not reason:
        raise PayoutError("Напишите причину корректировки.")
    _check_open_day(conn, day, today)
    if pieces is not None:
        if pieces != int(pieces) or not 1 <= int(pieces) <= ADJUST_PIECES_MAX:
            raise PayoutError("Количество шин: целое число от 1 до %d." % ADJUST_PIECES_MAX)
        pieces, amount = int(pieces), None
    elif amount is None:
        raise PayoutError("Укажите сумму или количество шин.")
    else:
        amount = round(float(amount), 2)
        if amount != amount or amount <= 0 or amount > 1000000:
            raise PayoutError("Сумма: больше 0 и не больше 1 000 000 ₽ (знак задаёт «Начислить» / «Удержать»).")
    rates = rates_on(conn, day, ids)
    report = report if report is not None else ledger_report(conn, LEDGER_FROM, today[:10], today[:10])
    sign = -1 if mode == "hold" else 1
    rows = []
    for pid in sorted(ids, key=lambda i: names[i]):
        if pieces is not None:
            if rates[pid] is None:
                raise PayoutError("Количество шин: в этот день выплата считалась за заказ, укажите сумму.")
            value = round(rates[pid] * pieces, 2)
        else:
            value = amount
        before = balance(conn, pid, today[:10], report)["total"]
        rows.append({"point_id": pid, "point": names[pid], "rate": rates[pid], "pieces": pieces or 0, "amount": round(sign * value, 2),
                     "before": before, "after": round(before + sign * value, 2)})
    return {"day": day, "mode": mode, "mode_name": MODES[mode], "reason": reason, "pieces": pieces, "amount": amount, "points": rows,
            "total": round(sum(r["amount"] for r in rows), 2)}


def adjust_many(conn, point_ids: Iterable[int], mode: str, amount: Optional[float], pieces: Optional[int], day: str, reason: str,
                now: str, author: str, expect: Optional[Dict[int, float]], today: Optional[str] = None,
                once: str = "") -> dict:
    """«Записать» of the preview: one correction a point (adjust: its item «adj:<id>», the audit), the sums counted again here; `expect`
    (point → the signed sum the person saw) is required — another sum now refuses it all. One write (BEGIN IMMEDIATE): all the points or
    none. Returns {ids, count, total}."""
    today = (today or now)[:10]
    if expect is None:
        raise PayoutError("Сначала проверьте корректировку в окне «было → станет» и нажмите «Записать».")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        form_once.take(conn, once, now)
        plan = adjust_plan(conn, point_ids, mode, amount, pieces, day, reason, today)
        if {int(k): round(float(v), 2) for k, v in expect.items()} != {r["point_id"]: r["amount"] for r in plan["points"]}:
            raise PayoutError("Суммы изменились (ставка или точки): проверьте и подтвердите ещё раз.")
        ids = []
        for r in plan["points"]:                     # by the count adjust() starts the reason with COUNTED itself
            ids.append(adjust(conn, r["point_id"], None if plan["pieces"] else abs(r["amount"]), plan["reason"], plan["day"], now, author,
                              pieces=plan["pieces"], hold=mode == "hold", commit=False))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"ids": ids, "count": len(ids), "total": plan["total"]}


def _adjust_items(conn, chosen: Iterable[Tuple[int, str]]) -> List[Tuple[int, str, str]]:
    """(point, «adj:<id>», its day) of the chosen corrections; anything else is refused."""
    out = []
    for pid, item in sorted({(int(p), str(i)) for p, i in chosen}):
        bits = item.split(":")
        if bits[0] != "adj" or len(bits) != 2 or not (bits[1].isascii() and bits[1].isdigit()):
            raise PayoutError("Отметьте только корректировки.")
        row = conn.execute("SELECT day FROM point_adjust WHERE id = ? AND point_id = ?", (int(bits[1]), pid)).fetchone()
        if row is None:
            raise PayoutError("Такой корректировки нет.")
        out.append((pid, item, row[0]))
    if not out:
        raise PayoutError("Отметьте корректировки.")
    return out


def cancel_adjust(conn, chosen: Iterable[Tuple[int, str]], reason: str, now: str, author: str) -> int:
    """«Отменить корректировку» (the owner 2026-12-01): its sum becomes 0 (fix_items: the row stays, the sum set is kept and taken back by
    restore_adjust) — everywhere: the ledger, the report, the analytics, the point's page; a correction already «Рассчитан» shows
    «Переплата / к удержанию». A reason is required; a correction of a closed period of «Раздел прибыли» is refused. Audited."""
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise PayoutError("Напишите, почему отменяете корректировку.")
    found = _adjust_items(conn, chosen)
    fixed = order_report.fixes(conn)
    for pid, item, day in found:
        _check_open_day(conn, day, now[:10], "Отмену корректировки")
        if ((fixed.get((pid, item)) or {}).get("adj") or {}).get("amount", None) == 0:
            raise PayoutError("Корректировка уже отменена.")
    done = fix_items(conn, [(p, i) for p, i, _ in found], "all", 0, CANCELLED + ": " + reason, now, author, today=now[:10])
    store.write_audit(conn, now, author, "point_adjust_cancel", {"items": ["%d|%s" % (p, i) for p, i, _ in found], "reason": reason})
    return done


def restore_adjust(conn, chosen: Iterable[Tuple[int, str]], now: str, author: str) -> int:
    """«Вернуть корректировку»: the sum set by the office (a cancel or a sum changed) is taken back (unfix_items); the correction counts with
    its own sum again. A closed period of «Раздел прибыли» refuses it."""
    found = _adjust_items(conn, chosen)
    for pid, item, day in found:
        _check_open_day(conn, day, now[:10], "Возврат корректировки")
    return unfix_items(conn, [(p, i) for p, i, _ in found], now, author)


def set_source_point(conn, order_id: int, value, was, now: str, author: str) -> bool:
    """«Какая точка передала клиента» of the order window (ТЗ 92): the client a point gave by phone is its handed client — its bonus a tyre
    when the order is «Выполнено», its «Бонусы», its KPI. Only with «Откуда клиент» = «Передал ПВЗ»; another source clears it. A field left
    as the window showed it (`was`) changes nothing. The journal and the audit get it. True if it changed."""
    row = conn.execute("SELECT source FROM order_card WHERE id = ?", (int(order_id),)).fetchone()
    if row is None:
        raise PayoutError("Такого заказа нет.")
    text = str(value or "").strip()
    if text == str(was or "").strip() and row[0] == "pvz":
        return False
    point_id = None
    if text and row[0] == "pvz":
        if not text.isdigit():
            raise PayoutError("Точка выбрана неверно.")
        point_id = int(text)
    old = conn.execute("SELECT point_id FROM order_source_point WHERE order_id = ?", (int(order_id),)).fetchone()
    old = old[0] if old else None
    if old == point_id:
        return False
    name = ""
    if point_id is not None:
        found = conn.execute("SELECT name FROM point WHERE id = ?", (point_id,)).fetchone()
        if found is None:
            raise PayoutError("Такой точки нет.")
        name = found[0]
        _source_guard(conn, order_id, now, lambda: conn.execute(
            "INSERT OR REPLACE INTO order_source_point (order_id, point_id, at, author) VALUES (?,?,?,?)", (int(order_id), point_id, now, author)))
        orders.add_event(conn, int(order_id), now, author, "field", "Откуда клиент: передала точка «%s» — ей бонус за каждую шину, когда заказ выполнен" % name)
    else:
        _source_guard(conn, order_id, now, lambda: conn.execute("DELETE FROM order_source_point WHERE order_id = ?", (int(order_id),)))
        orders.add_event(conn, int(order_id), now, author, "field", "Откуда клиент: точка больше не указана — бонус точке не начисляется")
    store.write_audit(conn, now, author, "order_source_point", {"order": int(order_id), "point": point_id, "name": name, "from": old})
    return True


SOURCE_WHAT = "смена точки, передавшей клиента, по заказу №%d"


def _source_guard(conn, order_id: int, now: str, change) -> None:
    """The change of «Какая точка передала клиента» in a savepoint: a bonus of the handoff or a KPI premium of a closed period of «Раздел
    прибыли» it would change — undone, PayoutError (the audit 2026-12-04, as #168/#180). Always the whole count, no filter by the days of
    the order (the review of #181): the KPI premiums of a month run by the days of the sales — a handed order of an open day moves the
    premiums of the later days of its month, a closed week among them. A rare action."""
    from . import point_arrival
    closed = point_arrival._closed_refusal(conn, now[:10], SOURCE_WHAT % int(order_id), change)
    if closed:
        raise PayoutError(closed)


REQUEST_FIELDS = ("id", "point_id", "at", "author", "amount", "items", "task_id", "closed_at", "closed_by")


def last_request(conn, point_id: int, owed: Iterable[str]) -> Optional[dict]:
    """The point's last request; `open` while the office has not closed it and an item of it is still owed (`owed`: balance()["items"])."""
    row = conn.execute("SELECT %s FROM point_paid_request WHERE point_id = ? ORDER BY id DESC LIMIT 1" % ", ".join(REQUEST_FIELDS),
                       (int(point_id),)).fetchone()
    if row is None:
        return None
    out = dict(zip(REQUEST_FIELDS, row))
    out["items"] = json.loads(out["items"] or "[]")
    owed = set(owed)
    out["open"] = out["closed_at"] is None and any(i in owed for i in out["items"])
    return out


def open_requests(conn, today: str, report: Optional[dict] = None) -> Dict[int, dict]:
    """Point → its last request while it waits for the office (`report`: a build that holds LEDGER_FROM..today)."""
    out = {}
    for (pid,) in conn.execute("SELECT DISTINCT point_id FROM point_paid_request").fetchall():
        found = last_request(conn, pid, balance(conn, pid, today, report)["items"])
        if found and found["open"]:
            out[pid] = found
    return out


def close_request(conn, request_id: int, now: str, author: str) -> bool:
    """The office closes a request (the cash checked, settled otherwise) and its task to the admin, if still open: audited. True if it was
    open."""
    row = conn.execute("SELECT point_id, task_id FROM point_paid_request WHERE id = ? AND closed_at IS NULL", (int(request_id),)).fetchone()
    if row is None:
        return False
    conn.execute("UPDATE point_paid_request SET closed_at = ?, closed_by = ? WHERE id = ?", (now, author, int(request_id)))
    if row[1]:
        conn.execute("UPDATE callback_task SET done_at = ?, done_by = ? WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL",
                     (now, author, row[1]))
    store.write_audit(conn, now, author, "point_paid_request_closed", {"request": int(request_id), "point": row[0]})
    return True


def request(conn, point_id: int, today: str, now: str, author: str) -> dict:
    """«Вычли с кассы и получили бонусы» of a point: a request to the office with the point's account now and a task to the admin. The
    sum is not zeroed: it leaves the debt when the office marks it «Рассчитан». A second request while one waits is refused."""
    from . import order_notify, tasks
    row = conn.execute("SELECT name FROM point WHERE id = ?", (int(point_id),)).fetchone()
    if row is None:
        raise PayoutError("Такой точки нет.")
    report = order_report.build(conn, LEDGER_FROM, today)
    debt = balance(conn, point_id, today, report)
    waiting = last_request(conn, point_id, debt["items"])
    if waiting and waiting["open"]:
        raise PayoutError("Запрос уже отправлен: ждём, пока офис проверит кассу и отметит «Рассчитан».")
    if debt["total"] <= 0:
        raise PayoutError("Нечего рассчитывать: всё уже рассчитано.")
    owner = order_notify.get_owner_login(conn)
    task_id = tasks.add(conn, kind="other", title=(REQUEST_TASK % (row[0], _money(debt["total"])))[:tasks.TITLE_MAX], due_at=now[:16],
                        note="Выплаты точкам → «%s»: %d поз. /points/payouts?p=%d" % (row[0], debt["count"], int(point_id)), now=now, author=author,
                        assignee=owner, owner_login=owner, commit=False)
    request_id = conn.execute("INSERT INTO point_paid_request (point_id, at, author, amount, items, task_id) VALUES (?,?,?,?,?,?)",
                              (int(point_id), now, author, debt["total"], json.dumps(debt["items"]), task_id)).lastrowid
    store.write_audit(conn, now, author, "point_paid_request", {"point": int(point_id), "amount": debt["total"], "count": debt["count"],
                                                                "task": task_id, "request": request_id})
    return {"id": request_id, "amount": debt["total"], "task_id": task_id}


# ---- «Закрыть расчёт по дату (обнулить)» (the owner 2026-12-01) --------------------------------------------------------------------------
# The points were paid for everything up to a day: every item of the ledger with its day up to it and something owed (not paid, a
# «доплата», an overpayment to hold back) gets «Рассчитан» in one press — the same payment rows as «Рассчитан» (settle: counted on the
# server, a hold-back below 0), kept in point_close to be cancelled together («Отменить закрытие»: only the rows of this closing). «К
# начислению» (a chain without its end) has no item: it is never touched and is paid in the new period when its end comes. Nothing new of
# the count: only settle's rows. The DDS of «Финансы» reads them as one payment a point on the day of the press (finance_ledger); a
# closing or its cancel is refused on a day of a closed period of «Раздел прибыли» (finance.check_open).

CLOSE_FIELDS = ("id", "upto", "point_id", "at", "author", "amount", "count", "detail", "cancelled_at", "cancelled_by")


def ru_day(iso: str) -> str:
    return "%s.%s.%s" % (iso[8:10], iso[5:7], iso[:4]) if len(iso or "") >= 10 else str(iso or "")


def default_close_day(today: str) -> str:
    """The last day of the month before `today`'s."""
    return (date.fromisoformat(today[:10]).replace(day=1) - timedelta(days=1)).isoformat()


def _next_day(day: str) -> str:
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def _check_upto(upto, today: str) -> str:
    try:
        day = date.fromisoformat(str(upto or "").strip()[:10]).isoformat()
    except ValueError:
        raise PayoutError("Укажите дату, по которую закрыть расчёт.")
    if day < LEDGER_FROM:
        raise PayoutError("Учёт ведётся с %s: дата закрытия не раньше." % ru_day(LEDGER_FROM))
    if day > today[:10]:
        raise PayoutError("Дата закрытия не может быть позже сегодняшней.")
    return day


def _one(point_id) -> Optional[int]:
    """The point of a closing: an int, None (all the points), or a list of the points checked (the owner 2026-12-01, «Полностью рассчитать
    выбранные точки») — one of them is that point, several are None here (each gets its own closing)."""
    if isinstance(point_id, (list, tuple, set, frozenset)):
        ids = sorted({int(p) for p in point_id})
        return ids[0] if len(ids) == 1 else None
    return None if point_id is None else int(point_id)


def _scope(conn, point_id) -> Dict[int, str]:
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point ORDER BY name")}
    if point_id is None:
        return names
    ids = sorted({int(p) for p in point_id}) if isinstance(point_id, (list, tuple, set, frozenset)) else [int(point_id)]
    if not ids:
        return names
    if set(ids) - set(names):
        raise PayoutError("Такой точки нет.")
    return {pid: names[pid] for pid in ids}


def close_preview(conn, upto, point_id, today: str, report: Optional[dict] = None) -> dict:
    """What «Закрыть расчёт по `upto`» marks, point by point (all of them with `point_id` None): {upto, since, points: [{point_id,
    point, count, amount (the sum of the rows to write: a hold-back below 0), unpaid, extra, over, later_count, later_amount (owed after
    `upto`: stays), waiting_count, waiting_pieces, waiting_sum («К начислению»: stays)}], count, amount, waiting_*, later_*, picked (the
    items to mark), point_ids (the points checked, if several: each gets its own closing)}. `point_id`: a point, None (all), a list."""
    upto = _check_upto(upto, today)
    names = _scope(conn, point_id)
    several = sorted(names) if isinstance(point_id, (list, tuple, set, frozenset)) and len(names) > 1 and len(point_id) else []
    point_id = _one(point_id) if not several else None
    report = report if report is not None else ledger_report(conn, LEDGER_FROM, upto, today[:10])
    per = {pid: {"point_id": pid, "point": name, "count": 0, "amount": 0.0, "unpaid": 0.0, "extra": 0.0, "over": 0.0, "cash": 0.0, "later_count": 0,
                 "later_amount": 0.0, "waiting_count": 0, "waiting_pieces": 0, "waiting_sum": 0.0} for pid, name in names.items()}
    picked = []
    for e in net_cash([e for e in items(conn, LEDGER_FROM, upto, point_id, report) if e["due"]]):
        if e["due"] and e["point_id"] in per:
            got = per[e["point_id"]]
            got["count"] += 1
            got["amount"] = round(got["amount"] + e["due"], 2)
            got[e["status"]] = round(got[e["status"]] + e["due"], 2)
            picked.append(e)
    if upto < today[:10]:
        for e in items(conn, _next_day(upto), today[:10], point_id, report):
            if e["due"] and e["point_id"] in per:
                per[e["point_id"]]["later_count"] += 1
                per[e["point_id"]]["later_amount"] = round(per[e["point_id"]]["later_amount"] + e["due"], 2)
    for w in order_report.waiting(conn, today[:10], point_id):
        if w["point_id"] in per:
            got = per[w["point_id"]]
            got["waiting_count"] += 1
            got["waiting_pieces"] += int(w["pieces"] or 0)
            got["waiting_sum"] = round(got["waiting_sum"] + w["expected"], 2)
    rows = sorted(per.values(), key=lambda p: p["point"])
    out = {"upto": upto, "since": _next_day(upto), "point_id": point_id, "point_ids": several, "points": rows, "picked": picked}
    for key in ("count", "later_count", "waiting_count", "waiting_pieces"):
        out[key] = sum(p[key] for p in rows)
    for key in ("amount", "later_amount", "waiting_sum"):
        out[key] = round(sum(p[key] for p in rows), 2)
    return out


def _finance_open(conn, day: str) -> None:
    from . import finance
    try:
        finance.check_open(conn, day)
    except finance.FinanceError as err:
        raise PayoutError(str(err))


def close_period(conn, upto, point_id, now: str, author: str, expect: Optional[Dict[int, float]],
                 today: Optional[str] = None) -> dict:
    """«Закрыть расчёт по дату»: «Рассчитан» of every item owed with its day up to `upto` of the point (all points with None) — settle's
    rows, the sums counted here. `expect` (point → the sum the person confirmed in the window) is required: no window, no closing; another
    sum now refuses it all (the window asks again). One write at a time (BEGIN IMMEDIATE). The closing (point_close) keeps its rows, the sums
    of each point and of «К начислению» left; the audit and the orders' journal get it. Returns {id, count, amount, upto, points}.
    `point_id` a list of several points («Полностью рассчитать выбранные точки», the owner 2026-12-01): the same, one closing a point (each
    cancelled on its own), all of them in the one write; `id` is the last one's."""
    today = (today or now)[:10]
    if expect is None:
        raise PayoutError("Сначала проверьте суммы в окне подтверждения и нажмите «Подтвердить».")
    _finance_open(conn, now[:10])
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        found = close_preview(conn, upto, point_id, today)
        sums = {p["point_id"]: p["amount"] for p in found["points"] if p["count"]}
        asked = {int(k): round(float(v), 2) for k, v in expect.items()}
        asked = {k: v for k, v in asked.items() if v or k in sums}
        if asked != sums or {int(k) for k in expect} - {p["point_id"] for p in found["points"]}:
            raise PayoutError("Суммы изменились, пока было открыто окно: проверьте и подтвердите ещё раз.")
        if not found["picked"]:
            covered = {pid for c in closings(conn) if not c["cancelled_at"] and c["upto"] >= found["upto"] for pid in c["points"]}
            if {p["point_id"] for p in found["points"]} <= covered:
                raise PayoutError("Расчёт уже закрыт по %s: отмечать нечего." % ru_day(found["upto"]))
        for e in found["picked"]:
            if _paid_now(conn, e["point_id"], e["item"]) != round(e["paid_sum"], 2):
                raise PayoutError("Эту позицию только что рассчитали: обновите страницу.")
        keep = ("point", "count", "amount", "waiting_count", "waiting_pieces", "waiting_sum")
        groups = [(p["point_id"], [p], [e for e in found["picked"] if e["point_id"] == p["point_id"]]) for p in found["points"]] \
            if found["point_ids"] else [(found["point_id"], found["points"], found["picked"])]
        covered = {pid for c in closings(conn) if not c["cancelled_at"] and c["upto"] >= found["upto"] for pid in c["points"]}
        for owner, rows, picked in groups:
            if found["point_ids"] and not picked and owner in covered:      # several points: one already closed gets no empty closing
                continue
            ids: List[int] = []
            amount, count = round(sum(e["due"] for e in picked), 2), len(picked)
            if picked:
                _write_settle(conn, picked, amount, now, author, ids)
            detail = {"points": {str(p["point_id"]): {k: p[k] for k in keep} for p in rows}, "ids": ids}
            close_id = conn.execute("INSERT INTO point_close (upto, point_id, at, author, amount, count, detail) VALUES (?,?,?,?,?,?,?)",
                                    (found["upto"], owner, now, author, amount, count, json.dumps(detail, ensure_ascii=False))).lastrowid
            store.write_audit(conn, now, author, "point_close", {"id": close_id, "upto": found["upto"], "count": count, "amount": amount,
                                                                 "waiting": round(sum(p["waiting_sum"] for p in rows), 2),
                                                                 "points": {p["point"]: p["amount"] for p in rows}})
    except Exception:
        conn.rollback()
        raise
    return {"id": close_id, "count": found["count"], "amount": found["amount"], "upto": found["upto"], "points": found["points"]}


def closings(conn, point_id: Optional[int] = None) -> List[dict]:
    """The closings, the latest day first: {id, upto, since, point_id (None: all the points), at, author, amount, count, points ({point →
    {point, count, amount, waiting_*}}), ids, cancelled_at, cancelled_by}; with `point_id`, those of that point."""
    out = []
    for row in conn.execute("SELECT %s FROM point_close ORDER BY upto DESC, id DESC" % ", ".join(CLOSE_FIELDS)):
        c = dict(zip(CLOSE_FIELDS, row))
        detail = json.loads(c.pop("detail") or "{}")
        c["points"] = {int(k): v for k, v in (detail.get("points") or {}).items()}
        c["ids"] = detail.get("ids") or []
        c["since"] = _next_day(c["upto"])
        if point_id is None or int(point_id) in c["points"]:
            out.append(c)
    return out


def last_close(conn, point_id: int) -> Optional[dict]:
    """The point's closing in force with the latest day (not cancelled), else None: «Рассчитано по …, текущий период с …»."""
    for c in closings(conn, point_id):
        if not c["cancelled_at"]:
            return c
    return None


def period_from(conn, point_id: Optional[int] = None) -> str:
    """The first day of the current period (the owner 2026-12-05: «отсчёт с 1 декабря везде»): the day after the point's closing in force
    («Закрыть расчёт по дату»), else LEDGER_FROM; for all the points (None) — the earliest of theirs, so no point's open day is hidden."""
    if point_id is not None:
        c = last_close(conn, point_id)
        return c["since"] if c else LEDGER_FROM
    from . import order_points
    ids = [p["id"] for p in order_points.list_points(conn)]
    return min((period_from(conn, pid) for pid in ids), default=LEDGER_FROM)


def cancel_close(conn, close_id: int, now: str, author: str) -> dict:
    """«Отменить закрытие»: the payment rows of this closing still in force are cancelled (kept, marked, as unsettle); the payments made
    otherwise (before it, a «доплата» after it) stay. The orders' journal and the audit get it. One write at a time (BEGIN IMMEDIATE): two
    presses never write the journal twice. Returns {count, amount}."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        return _cancel_close(conn, close_id, now, author)
    except Exception:
        conn.rollback()
        raise


def _cancel_close(conn, close_id: int, now: str, author: str) -> dict:
    found = [c for c in closings(conn) if c["id"] == int(close_id)]
    if not found:
        raise PayoutError("Такого закрытия нет.")
    c = found[0]
    if c["cancelled_at"]:
        raise PayoutError("Это закрытие уже отменено.")
    _finance_open(conn, c["at"][:10])
    rows: list = []
    for chunk in range(0, len(c["ids"]), 500):
        part = c["ids"][chunk:chunk + 500]
        rows += conn.execute("SELECT id, point_id, item, amount FROM point_paid WHERE cancelled_at IS NULL AND id IN (%s)"
                             % ",".join("?" * len(part)), part).fetchall()
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    for chunk in range(0, len(rows), 500):
        part = [r[0] for r in rows[chunk:chunk + 500]]
        conn.execute("UPDATE point_paid SET cancelled_at = ?, cancelled_by = ? WHERE id IN (%s)" % ",".join("?" * len(part)), [now, author] + part)
    for _, pid, item, amount in rows:
        order_id = _parts(item)["order"]
        if order_id:
            orders.add_event(conn, order_id, now, author, "field", "Закрытие расчёта по %s отменено: %s снова к выплате точке «%s»" % (
                ru_day(c["upto"]), _money(amount), names.get(pid, pid)))
    amount = round(sum(r[3] for r in rows), 2)
    conn.execute("UPDATE point_close SET cancelled_at = ?, cancelled_by = ? WHERE id = ?", (now, author, int(close_id)))
    store.write_audit(conn, now, author, "point_close_cancel", {"id": int(close_id), "upto": c["upto"], "count": len(rows), "amount": amount})
    return {"count": len(rows), "amount": amount}


def payments(conn, start: str, end: str, point_id: Optional[int] = None) -> List[dict]:
    """«История расчётов»: each press of «Рассчитан» (the rows of a point written at one moment, as the DDS reads them) of start..end by its
    day, the newest first: {point_id, point, at, author, count, amount (of the rows in force), cancelled (all its rows cancelled), close
    (the closing it is of, or None)}."""
    query = "SELECT id, point_id, paid_at, author, amount, cancelled_at, item FROM point_paid WHERE substr(paid_at, 1, 10) BETWEEN ? AND ?"
    args: list = [start, end]
    if point_id is not None:
        query, args = query + " AND point_id = ?", args + [int(point_id)]
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    of_close = {i: c for c in closings(conn) for i in c["ids"]}
    groups: Dict[Tuple[int, str], dict] = {}
    for row_id, pid, at, who, amount, cancelled, item in conn.execute(query + " ORDER BY id", args):
        got = groups.setdefault((pid, at), {"point_id": pid, "point": names.get(pid, "точка №%d" % pid), "at": at, "author": who, "count": 0,
                                            "amount": 0.0, "active": 0, "close": None, "cash": False})
        got["cash"] = got["cash"] or item.startswith("cash:")             # «Сняли с кассы» of the point
        got["count"] += 1
        if not cancelled:
            got["active"] += 1
            got["amount"] = round(got["amount"] + amount, 2)
        got["close"] = got["close"] or of_close.get(row_id)
    out = [g for g in groups.values() if not (g["active"] and abs(g["amount"]) < 0.005)]   # a press netted to 0 ₽ by «Сняли с кассы»: not a payment
    for g in out:
        g["cancelled"] = not g["active"]
    return sorted(out, key=lambda g: (g["at"], g["point"]), reverse=True)


def last_paid(conn) -> Dict[int, str]:
    """Point → the moment of its last «Рассчитан» in force."""
    return {r[0]: r[1] for r in conn.execute("SELECT point_id, MAX(paid_at) FROM point_paid WHERE cancelled_at IS NULL GROUP BY point_id")}
