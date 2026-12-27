"""«Сняли с кассы» (ТЗ стр. 107, the owner 2026-12-08, answer 7): the point takes its money from the till itself — a day and any sum (a
comment optional). It is a payment to the point at once: a row of point_paid (item «cash:<id>», the day the point typed, so the DDS reads it
as every payment to a point — finance_ledger.point_payments — on that day) and «К выплате» (point_payouts.balance) falls by the sum.

The limit: no more than «К выплате» + the threshold of the office's settings (OVER_KEY, 3 000 ₽ by default). Taken more than owed, the
balance goes below 0 — «Долг точки», covered by the next accruals (the fee, the bonuses, the KPI): the balance is the sum of everything
owed and paid, so a new accrual simply lifts it.

The office («Выплаты точкам → Снятия с кассы», owner/partner) sees the feed, marks «Подтверждено офисом» (a mark only, no money) or cancels
one with a reason (kept, marked; its payment row is cancelled). A withdrawal already netted by «Рассчитан» / «Закрыть расчёт» is cancelled
only after that settle is cancelled. A day in a closed period of «Раздел прибыли» (finance.closed_period) or up to the point's closing
(«Закрыть расчёт по дату») is refused, for a new withdrawal and for a cancel. Everything is audited."""
from __future__ import annotations

from datetime import date
from typing import Dict, Iterable, List, Optional

from . import form_once, point_payouts, store
from .point_payouts import PayoutError, _money, ru_day

OVER_KEY = "point_cash_over"           # app_state: how far below 0 a point may go («К выплате» + this), ₽
OVER_DEFAULT = 3000.0
OVER_MAX = 1000000.0
AMOUNT_MAX = 1000000.0
COMMENT_MAX = 300
STATES = {"all": "Все", "wait": "Ждут подтверждения", "ok": "Подтверждено офисом", "off": "Отменённые"}
FIELDS = ("id", "point_id", "day", "amount", "comment", "at", "author", "paid_id", "confirmed_at", "confirmed_by", "cancelled_at",
          "cancelled_by", "cancel_reason")


def over_limit(conn) -> float:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (OVER_KEY,)).fetchone()
    try:
        return round(float(row[0]), 2) if row else OVER_DEFAULT
    except (TypeError, ValueError):
        return OVER_DEFAULT


def set_over_limit(conn, value, now: str, author: str) -> bool:
    """The threshold (the owner's setting); audited. True if it changed."""
    value = round(float(value), 2)
    if value != value or not 0 <= value <= OVER_MAX:
        raise PayoutError("Порог: от 0 до 1 000 000 ₽.")
    was = over_limit(conn)
    if value == was:
        return False
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (OVER_KEY, repr(value)))
    store.write_audit(conn, now, author, "point_cash_over", {"from": was, "to": value})
    return True


def room(conn, point_id: int, today: str, report: Optional[dict] = None) -> dict:
    """{total («К выплате» now, below 0 — the debt), limit, available (the most the point may take now, ≥ 0)}."""
    total = point_payouts.balance(conn, point_id, today, report)["total"]
    limit = over_limit(conn)
    return {"total": total, "limit": limit, "available": max(0.0, round(total + limit, 2))}


def _check_day(conn, point_id: int, day, today: str, what: str) -> str:
    try:
        day = date.fromisoformat(str(day or "").strip()[:10]).isoformat()
    except ValueError:
        raise PayoutError("Укажите дату.")
    if day > today:
        raise PayoutError("Дата не позже сегодняшней.")
    if day < point_payouts.LEDGER_FROM:
        raise PayoutError("Учёт ведётся с %s: дата не раньше." % ru_day(point_payouts.LEDGER_FROM))
    from . import finance
    text = finance.closed_text(conn, day, what, today, "Укажите дату в открытом периоде.")
    if text:
        raise PayoutError(text)
    closed = point_payouts.last_close(conn, point_id)
    if closed and day <= closed["upto"]:
        raise PayoutError("Расчёт с точкой закрыт по %s: %s с датой %s нельзя. Укажите дату с %s." % (
            ru_day(closed["upto"]), what, ru_day(day), ru_day(closed["since"])))
    return day


def add(conn, point_id: int, day, amount, comment, now: str, author: str, today: Optional[str] = None, once: str = "") -> dict:
    """A withdrawal of the point: checked (the day, the sum, the limit counted inside one write: BEGIN IMMEDIATE), written as a payment.
    Returns {id, amount, total (К выплате after it)}."""
    today = (today or now)[:10]
    name = conn.execute("SELECT name FROM point WHERE id = ?", (int(point_id),)).fetchone()
    if name is None:
        raise PayoutError("Такой точки нет.")
    day = _check_day(conn, int(point_id), day, today, "снятие с кассы")
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise PayoutError("Сумма: нужно число.")
    if amount != amount or amount <= 0 or amount > AMOUNT_MAX:
        raise PayoutError("Сумма: больше 0 и не больше 1 000 000 ₽.")
    comment = " ".join(str(comment or "").split())[:COMMENT_MAX]
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        form_once.take(conn, once, now)                  # a double press of the same withdrawal: the key of the form
        got = room(conn, int(point_id), today)
        if amount > got["available"]:
            if got["available"] <= 0:
                raise PayoutError("Снять нельзя: долг точки уже %s, больше %s в долг снимать нельзя. Долг погасится начислениями." % (
                    _money(-got["total"]), _money(got["limit"])))
            raise PayoutError("Можно снять не больше %s: к выплате %s и ещё до %s в долг." % (
                _money(got["available"]), _money(got["total"]), _money(got["limit"])))
        cash_id = conn.execute("INSERT INTO point_cash (point_id, day, amount, comment, at, author) VALUES (?,?,?,?,?,?)",
                               (int(point_id), day, amount, comment, now, author)).lastrowid
        paid_id = conn.execute("INSERT INTO point_paid (point_id, item, amount, day, paid_at, author) VALUES (?,?,?,?,?,?)",
                               (int(point_id), "cash:%d" % cash_id, amount, day, day + now[10:], author)).lastrowid
        conn.execute("UPDATE point_cash SET paid_id = ? WHERE id = ?", (paid_id, cash_id))
        store.write_audit(conn, now, author, "point_cash", {"id": cash_id, "point": int(point_id), "point_name": name[0], "day": day,
                                                            "amount": amount, "comment": comment})
    except Exception:
        conn.rollback()
        raise
    conn.commit()                                       # the money first: a failed history record never takes it back
    _history(conn, now, author, int(point_id), "cash", "%s за %s%s" % (_money(amount), ru_day(day), " — " + comment if comment else ""))
    return {"id": cash_id, "amount": amount, "total": round(got["total"] - amount, 2)}


def _row(conn, cash_id: int) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM point_cash WHERE id = ?" % ", ".join(FIELDS), (int(cash_id),)).fetchone()
    return dict(zip(FIELDS, row)) if row else None


def confirm(conn, ids: Iterable[int], now: str, author: str) -> int:
    """«Подтверждено офисом» of the chosen withdrawals (not cancelled, not confirmed yet): a mark, the money is not touched. Audited."""
    done = 0
    for cash_id in sorted({int(i) for i in ids}):
        cur = conn.execute("UPDATE point_cash SET confirmed_at = ?, confirmed_by = ? WHERE id = ? AND confirmed_at IS NULL AND cancelled_at IS NULL",
                           (now, author, cash_id))
        if cur.rowcount:
            store.write_audit(conn, now, author, "point_cash_confirm", {"id": cash_id})
            row = _row(conn, cash_id)
            conn.commit()
            _history(conn, now, author, row["point_id"], "cash_ok", "%s за %s" % (_money(row["amount"]), ru_day(row["day"])))
            done += 1
    if not done:
        raise PayoutError("Отметьте снятия, которые ждут подтверждения.")
    return done


def cancel(conn, cash_id: int, reason, now: str, author: str) -> float:
    """«Отменить снятие» (the office, a reason): the payment row is cancelled, «К выплате» grows back. Refused in a closed period, and while
    a settle of the office has netted it (cancel that settle first). Returns the sum."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                     # one write at a time: a settle pressed meanwhile is seen below
    try:
        return _cancel(conn, cash_id, reason, now, author)
    except Exception:
        conn.rollback()
        raise


def _cancel(conn, cash_id: int, reason, now: str, author: str) -> float:
    found = _row(conn, cash_id)
    if found is None:
        raise PayoutError("Такого снятия нет.")
    if found["cancelled_at"]:
        raise PayoutError("Это снятие уже отменено.")
    reason = " ".join(str(reason or "").split())[:COMMENT_MAX]
    if not reason:
        raise PayoutError("Напишите причину отмены.")
    from . import finance
    text = finance.closed_text(conn, found["day"], "отмена снятия с кассы", now[:10], "Исправьте «Корректировкой» точки на первый открытый день.")
    if text:
        raise PayoutError(text)
    other = conn.execute("SELECT COUNT(*) FROM point_paid WHERE point_id = ? AND item = ? AND cancelled_at IS NULL AND id != ?",
                         (found["point_id"], "cash:%d" % found["id"], found["paid_id"] or 0)).fetchone()[0]
    if other:
        raise PayoutError("Снятие уже учтено в расчёте с точкой («Рассчитан» или «Закрыть расчёт»): сначала отмените тот расчёт.")
    if found["paid_id"]:
        conn.execute("UPDATE point_paid SET cancelled_at = ?, cancelled_by = ? WHERE id = ? AND cancelled_at IS NULL", (now, author, found["paid_id"]))
    cur = conn.execute("UPDATE point_cash SET cancelled_at = ?, cancelled_by = ?, cancel_reason = ? WHERE id = ? AND cancelled_at IS NULL",
                       (now, author, reason, found["id"]))
    if not cur.rowcount:
        raise PayoutError("Это снятие уже отменено.")
    store.write_audit(conn, now, author, "point_cash_cancel", {"id": found["id"], "point": found["point_id"], "amount": found["amount"],
                                                               "day": found["day"], "reason": reason})
    conn.commit()
    _history(conn, now, author, found["point_id"], "cash_cancel", "%s за %s — %s" % (_money(found["amount"]), ru_day(found["day"]), reason))
    return found["amount"]


def _history(conn, now: str, author: str, point_id: int, kind: str, text: str) -> None:
    """«История точки» (point_log; «Настройки → История → Точки»): when and who. Written after the money's writes (it commits)."""
    from . import point_log
    point_log.record(conn, now, author, point_id, kind, None, text)


def listing(conn, start: str, end: str, point_id: Optional[int] = None, state: str = "all") -> List[dict]:
    """The withdrawals of start..end by their day, the newest first: FIELDS + {point, state (wait/ok/off), settled (netted by a settle of
    the office)}."""
    query, args = "SELECT %s FROM point_cash WHERE day BETWEEN ? AND ?" % ", ".join(FIELDS), [start, end]
    if point_id is not None:
        query, args = query + " AND point_id = ?", args + [int(point_id)]
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    netted = {r[0] for r in conn.execute("SELECT DISTINCT p.item FROM point_paid p JOIN point_cash c ON p.item = 'cash:' || c.id "
                                         "WHERE p.cancelled_at IS NULL AND p.id != COALESCE(c.paid_id, 0)")}
    out = []
    for row in conn.execute(query + " ORDER BY day DESC, id DESC", args):
        c = dict(zip(FIELDS, row))
        c["point"] = names.get(c["point_id"], "точка №%d" % c["point_id"])
        c["state"] = "off" if c["cancelled_at"] else "ok" if c["confirmed_at"] else "wait"
        c["settled"] = "cash:%d" % c["id"] in netted
        if state in ("all", "") or c["state"] == state:
            out.append(c)
    return out


def waiting_count(conn) -> Dict[int, int]:
    """Point → its withdrawals waiting for the office's confirmation."""
    return {r[0]: r[1] for r in conn.execute("SELECT point_id, COUNT(*) FROM point_cash WHERE confirmed_at IS NULL AND cancelled_at IS NULL "
                                             "GROUP BY point_id")}
