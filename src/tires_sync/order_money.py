"""The block «Деньги» of the order's card (the owner 2026-12-23, plan «Навигация», step 1): how much the order is, how much is paid, what
is left, and in words how it is paid. Read only: nothing here writes, nothing here is counted anew — the figures are those the money
logic already keeps (the prepayment of the card, «Получено на карту», the B2B payments, the sale at the point), only gathered in one place.

The payment of an ordinary order is the issue at the point (the owner 2026-12-23: «оплата происходит, когда точка выдала заказ (авто)»):
the sale («Выдано» of the point, «Выполнено») takes the rest as paid at the point (finance_dds.wanted). By hand only the prepayment (the
client paid before the issue) and «Вернули клиенту». A B2B order of a catalog is paid by its payments (b2b_money)."""
from __future__ import annotations

from typing import Optional

CENT = 0.005


def _sale(conn, order_id: int) -> Optional[dict]:
    """The live sales of the order (as finance_dds._orders reads them: «Заказ №N»): the first day, the point, the revenue, who wrote it."""
    rows = conn.execute(
        "SELECT s.day, COALESCE(p.name, s.point, ''), s.sale_total, s.author FROM sale s LEFT JOIN point p ON p.id = s.point_id "
        "WHERE s.source = 'order' AND s.note = ? AND s.reversed_at IS NULL ORDER BY s.day, s.id", ("Заказ №%d" % order_id,)).fetchall()
    if not rows:
        return None
    return {"day": rows[0][0], "point": rows[0][1] or "", "revenue": round(sum(float(r[2] or 0) for r in rows), 2), "by": rows[0][3] or ""}



def summary(conn, order_id: int, total, money: bool) -> dict:
    """{total, paid, rest, state, sale, b2b, prepay}. `money`: the person sees the money of the business (the transfers on cards, the B2B
    payments); without it only what the window showed before (the prepayment of the card, the sale).
    state: «b2b» (a B2B order: its payments), «b2b_hidden» (a B2B order seen without the money right: no figures), «merged» (merged into
    another order: its money is there), «sold» (issued — paid at the issue), «tk» (sent by a carrier), «open» (to be paid at the issue),
    «closed» (closed without a sale: ОТХ, a return, a cancel). The orders merged into this one count with it, as ДДС counts them
    (finance_dds._sources, _cards, _receipts)."""
    from . import b2b_money, finance_dds, money_refund, order_intercity, order_prepay
    order_id = int(order_id)
    total = round(float(total or 0), 2)
    sources = finance_dds._sources(conn)
    row = conn.execute("SELECT c.prepay, c.prepay_amount, COALESCE(s.code, ''), COALESCE(s.kind, '') FROM order_card c "
                       "LEFT JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
    code, kind = (row[2], row[3]) if row else ("", "")
    how = order_prepay.get(conn, order_id)
    out = {"total": total, "prepay": 0.0, "prepay_way": how["way"], "prepay_by": "", "sale": None, "b2b": None, "paid": 0.0, "rest": 0.0,
           "at_issue": 0.0}
    if order_id in sources:                                     # merged into another order: its money lives there
        out.update(state="merged", into=sources[order_id])
        return out
    ids = [order_id] + sorted(s for s, t in sources.items() if t == order_id)
    marks = ",".join("?" * len(ids))
    from_balance = order_prepay.balance_ids(conn)               # a prepayment from the B2B balance is a B2B payment, not a card's own
    prepay = round(sum(float(r[1] or 0) for r in conn.execute(
        "SELECT id, prepay_amount FROM order_card WHERE prepay = 1 AND id IN (%s)" % marks, ids) if r[0] not in from_balance), 2)
    out["prepay"] = prepay if prepay > CENT else 0.0
    if row and row[0] and float(row[1] or 0) > CENT:
        got = conn.execute("SELECT updated_by FROM order_prepay WHERE order_id = ?", (order_id,)).fetchone()
        out["prepay_by"] = got[0] if got else ""
        out["own_prepay"] = round(float(row[1]), 2)
    out["sale"] = _sale(conn, order_id)
    login = b2b_money.login_of_order(conn, order_id)
    op = b2b_money.order_pay(conn, order_id) if money and login else None
    if op is not None:                                          # a B2B order of a catalog: its payments are its money
        entries = []
        bids = op["ids"]
        for e in conn.execute("SELECT kind, amount, day, author FROM b2b_money WHERE login = ? AND order_id IN (%s) AND undone_at = '' "
                              "AND kind IN ('pay', 'balance_pay', 'bonus_pay', 'refund') ORDER BY day, id" % ",".join("?" * len(bids)), [login] + bids):
            entries.append({"kind": e[0], "amount": float(e[1]), "day": e[2], "by": e[3]})
        out.update(b2b=dict(op, entries=entries), total=op["total"], paid=op["paid"], rest=op["due"], state="b2b")
        return out
    if login and not money and order_id in b2b_money.counted_orders(conn):
        out.update(state="b2b_hidden")                          # its payments are the money of the business: no figures here
        return out
    received = 0.0
    if money:                                                   # «Получено на карту» of the order(s), less «Вернули клиенту» (as ДДС)
        received = sum(float(r[0]) for r in conn.execute(
            "SELECT amount FROM finance_card_receipt WHERE deleted_at = '' AND order_id IN (%s)" % marks, ids))
        back = money_refund.by_order(conn)
        received = round(received - sum(back.get(i, 0.0) for i in ids), 2)
    sale = out["sale"]
    before = round(max(received, min(prepay, total) if total > CENT else prepay), 2)   # paid before the issue (ДДС: the prepayment over the transfers)
    if sale:
        tk = order_id in order_intercity.enabled_ids(conn) or code == "shipped"
        before = round(max(received, min(prepay, sale["revenue"])), 2)
        out.update(paid=sale["revenue"], rest=0.0, state="tk" if tk else "sold", at_issue=round(max(0.0, sale["revenue"] - before), 2))
        return out
    if kind != "open" and kind:                                 # no sale: only the money that came on cards and is not given back
        out.update(paid=max(0.0, received), rest=0.0, state="closed")
        return out
    out.update(paid=before, rest=round(max(0.0, total - before), 2), state="open")
    return out
