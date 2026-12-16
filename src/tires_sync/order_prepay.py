"""«Предоплата» of the order's card: who and how got it, full or «Частичная оплата» (the owner 2026-12-12, 2026-12-14).

The ways (order_prepay.way), each through the logic that is there already, nothing counted twice:
- «card» — a transfer on a card: a row of «Получено на карту» tied to the order (finance.add_receipt; `receipt_id` is ours), its receiver
  from «Получатели денег». ДДС takes it on its day into the receiver's wallet; the sale takes the sum of the order minus it (finance_dds).
  Our row follows the card: its sum, its receiver; the way changed or «Предоплата» taken off — our row is deleted (softly, in the journal).
  An order with rows of «Получено на карту» typed in «Финансах» is refused here: the receiver is named there.
- «cash» — the client left cash at the point: no row; on the day of the sale ДДС takes the prepayment into «Наличные у точек» (the wallet
  of the cash of the settings) instead of the wallet «предоплата без перевода».
- «balance» — a B2B order paid from the client's balance: a payment «Оплата с баланса» of b2b_money.pay (`b2b_entry` is ours). The card's
  sum is then that very payment: b2b_money (_outside) and ДДС (wanted) do not take it as money of its own.
- «» — not said: as before 2026-12-12 (ДДС: the wallet «предоплата без перевода» of the settings).

Full or partial (the owner 2026-12-14, instead of the tick «Оплачен полностью»): a prepayment is the whole order by default — «Сумма
предоплаты» is the sum of the order, written by itself and following it (`follow`, after the positions changed by a person). «Частичная
оплата» ticked: the sum typed stays; the rest (the order − the prepayment) is the client's debt of the order (`debt`) while the order is
open — at the sale ДДС takes that rest as paid at the point (finance_dds.wanted), as before. Stored: `full` 1 — whole; 0 — partial
(the orders before 2026-12-14 with their typed sums are partial: their sums never change by themselves).
«Списать КМ при выдаче» is gone (the owner 2026-12-14: it broke the gathering of «Списание КМ»): `km_auto` is kept in the table, never
read nor written; nothing here marks the codes."""
from __future__ import annotations

import logging
from typing import Optional

from . import orders

log = logging.getLogger("tires_sync.orders")

WAYS = {"card": "Перевод на карту", "cash": "Наличные — оставил на точке", "balance": "С баланса B2B-клиента"}
RECEIPT_COMMENT = "предоплата из карточки заказа"
CENT = 0.005
NO_SUM = ("Предоплата: в заказе нет позиций с ценой продажи — сумма заказа 0. Добавьте позиции или отметьте «Частичная оплата» и впишите "
          "сумму.")
# the client's debt of an order is shown while the order is open: an issue (done, shipped) takes the rest as paid at the sale (ДДС), the
# other ends (ОТХ, a return, a cancel) are no debt of the client
CLOSED_ROLES = ("done", "shipped", "oth", "return_agree", "return_given", "cancel", "return")


class PrepayError(orders.OrderError):
    """A refused choice; the text is for the person."""


def get(conn, order_id: int) -> dict:
    row = conn.execute("SELECT way, receiver, receipt_id, b2b_entry, full FROM order_prepay WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return {"way": "", "receiver": "", "receipt_id": None, "b2b_entry": None, "full": False}
    return {"way": row[0], "receiver": row[1], "receipt_id": row[2], "b2b_entry": row[3], "full": bool(row[4])}


def ways_of(conn, ids) -> dict:
    """Order → its way, for the orders that said one."""
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r[0]: r[1] for r in conn.execute("SELECT order_id, way FROM order_prepay WHERE way != '' AND order_id IN (%s)" % marks, ids)}


def balance_ids(conn) -> set:
    """The orders whose «Предоплата» is a payment from the B2B balance (not money of its own)."""
    return {r[0] for r in conn.execute("SELECT order_id FROM order_prepay WHERE way = 'balance'")}


def cash_ids(conn) -> set:
    return {r[0] for r in conn.execute("SELECT order_id FROM order_prepay WHERE way = 'cash'")}


def _put(conn, order_id: int, now: str, author: str, **values) -> None:
    conn.execute("INSERT INTO order_prepay (order_id, updated_at, updated_by) VALUES (?,?,?) ON CONFLICT(order_id) DO NOTHING",
                 (order_id, now, author))
    sets = ", ".join("%s = ?" % k for k in values)
    conn.execute("UPDATE order_prepay SET %s, updated_at = ?, updated_by = ? WHERE order_id = ?" % sets,
                 tuple(values.values()) + (now, author, order_id))


def order_sum(conn, order_id: int) -> float:
    row = conn.execute("SELECT COALESCE(SUM(qty * sale_unit), 0) FROM order_item WHERE order_id = ?", (order_id,)).fetchone()
    return round(float(row[0] or 0), 2)


def _drop_receipt(conn, order_id: int, was: dict, now: str, author: str, names) -> None:
    from . import finance
    if not was["receipt_id"]:
        return
    try:
        finance.get_receipt(conn, was["receipt_id"])
    except finance.FinanceError:                                    # deleted in «Финансах» already: nothing to undo
        _put(conn, order_id, now, author, receipt_id=None)
        return
    try:
        finance.delete_receipt(conn, was["receipt_id"], now, author, names)
    except finance.FinanceError as err:                             # a closed period: the row stays, so does the way
        raise PrepayError("Запись «Получено на карту» не удалить: %s" % err)
    _put(conn, order_id, now, author, receipt_id=None)


def _drop_balance(conn, order_id: int, was: dict, login: str, now: str, author: str) -> None:
    from . import b2b_money
    if not was["b2b_entry"]:
        return
    live = conn.execute("SELECT 1 FROM b2b_money WHERE id = ? AND undone_at = ''", (was["b2b_entry"],)).fetchone()
    if live:
        try:
            b2b_money.undo(conn, login, was["b2b_entry"], "предоплата изменена в карточке заказа №%d" % order_id, now, author)
        except b2b_money.MoneyError as err:
            raise PrepayError("Оплату с баланса не отменить: %s" % err)
    _put(conn, order_id, now, author, b2b_entry=None)


NO_WAY = ("Как получена предоплата: выберите «Перевод на карту» и кто получил, или «Наличные — оставил на точке». Деньги без получателя "
          "не считаются.")


def apply(conn, order_id: int, form, now: str, author: str, today: str, receivers: set, names, require_way: bool = False) -> Optional[str]:
    """After the card's fields are saved (committed): the way, the receiver, full or partial of `form` (prepay_way, prepay_receiver,
    prepay_partial — «1»: «Частичная оплата», else the whole order). `require_way` (the forms of the office since 2026-12-15): a prepayment
    without the way is refused (NO_WAY). Commits. Returns a text for the person or None; a refusal raises PrepayError (nothing of it is kept)."""
    from . import b2b_money, finance
    card = orders._row(conn, order_id)
    was = get(conn, order_id)
    way = str(form.get("prepay_way") or "").strip()
    receiver = str(form.get("prepay_receiver") or "").strip()
    full = str(form.get("prepay_partial") or "") != "1"
    login = b2b_money.login_of_order(conn, order_id)
    if was["way"] == "balance" and was["b2b_entry"] and b2b_entry_amount(conn, was) < 0:
        # the payment from the balance was undone in the client's card: never paid again by itself — a person chooses anew
        _put(conn, order_id, now, author, way="", b2b_entry=None)
        orders.add_event(conn, order_id, now, author, "field", "Оплату предоплаты с баланса отменили в карточке B2B-клиента: способ снят")
        conn.commit()
        if way == "balance":
            raise PrepayError("Оплату с баланса отменили в карточке B2B-клиента. Выберите способ заново и сохраните.")
        was = get(conn, order_id)
    if way not in WAYS and way:
        raise PrepayError("Как получена предоплата: выберите из списка.")
    if way == "balance" and not login:
        raise PrepayError("«С баланса» — только для заказа B2B-клиента.")
    if not card["prepay"]:                                          # «Предоплата» off: nothing of ours stays
        if was["way"] == "card":
            _drop_receipt(conn, order_id, was, now, author, names)
        if was["way"] == "balance":
            _drop_balance(conn, order_id, was, login, now, author)
        if was != get(conn, order_id) or was["way"] or was["full"]:
            _put(conn, order_id, now, author, way="", receiver="", full=0)
            conn.commit()
        return None
    if require_way and not way:                                     # the owner 2026-12-15: money without a receiver is not counted
        raise PrepayError(NO_WAY)
    text = None
    if full:
        total = order_sum(conn, order_id)
        if total < CENT:
            raise PrepayError(NO_SUM)
        if abs(float(card["prepay_amount"] or 0) - total) >= CENT:
            orders.update_card(conn, order_id, {"prepay_amount": "%.2f" % total}, now, author, commit=False)
            text = "Сумма предоплаты = сумма заказа: %s ₽." % ("%.2f" % total).rstrip("0").rstrip(".")
            card = orders._row(conn, order_id)
    amount = round(float(card["prepay_amount"] or 0), 2)
    if way == "card" and not receiver:
        raise PrepayError("«Перевод на карту»: выберите, кто получил.")
    if way == "balance":                                            # checked before anything of the old way is undone
        ours = max(0.0, b2b_entry_amount(conn, was))
        if amount > b2b_money.balance(conn, login) + ours + CENT:
            raise PrepayError("На балансе клиента меньше: %s ₽." % ("%.2f" % b2b_money.balance(conn, login)).rstrip("0").rstrip("."))
    if was["way"] == "card" and way != "card":
        _drop_receipt(conn, order_id, was, now, author, names)
    if was["way"] == "balance" and (way != "balance" or b2b_entry_amount(conn, was) != amount):
        conn.commit()
        _drop_balance(conn, order_id, was, login, now, author)
        was = get(conn, order_id)
    if way == "card":
        if receiver not in receivers and receiver != was["receiver"]:
            raise PrepayError("Кто получил: выберите из списка получателей.")
        from . import money_refund                                  # given back to the client (2026-12-16): no longer the order's money
        others = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE order_id = ? AND deleted_at = '' AND id != ?",
                              (order_id, was["receipt_id"] or 0)).fetchone()[0]
        if float(others) - sum(money_refund.allocated(conn, order_id).values()) >= CENT:
            raise PrepayError("По заказу уже есть «Получено на карту» в «Финансах»: кто получил — указан там.")
        mine = None
        if was["receipt_id"]:
            try:
                mine = finance.get_receipt(conn, was["receipt_id"])
            except finance.FinanceError:
                mine = None
        if mine is None:
            got = finance.add_receipt(conn, today, receiver, "%.2f" % amount, str(order_id), RECEIPT_COMMENT, now, author,
                                      receivers | {receiver}, names, add_paid=full)
            _put(conn, order_id, now, author, receipt_id=got["id"])
        else:
            # a part given back to the client («Вернули клиенту», 2026-12-16) stays on the transfer: the card's sum is what is left of it
            back = money_refund.allocated(conn, order_id).get(mine["receiver"], 0.0)     # of merged orders: its part (variant «а»)
            if mine["receiver"] != receiver or abs(mine["amount"] - amount - back) >= CENT:
                finance.update_receipt(conn, mine["id"], mine["day"], receiver, "%.2f" % (amount + back), str(order_id), mine["comment"], now,
                                       author, receivers | {receiver}, names)
    elif receiver and way != "card":
        receiver = ""
    _put(conn, order_id, now, author, way=way, receiver=receiver if way == "card" else "", full=int(full))
    conn.commit()
    if way == "balance" and not get(conn, order_id)["b2b_entry"]:
        try:
            b2b_money.pay(conn, login, order_id, {"source": "balance", "amount": "%.2f" % amount, "comment": "предоплата из карточки заказа"},
                          now, author, today)
        except b2b_money.MoneyError as err:
            _put(conn, order_id, now, author, way=was["way"])
            conn.commit()
            raise PrepayError("С баланса не списано: %s" % err)
        entry = conn.execute("SELECT MAX(id) FROM b2b_money WHERE login = ? AND kind = 'balance_pay' AND undone_at = ''",
                             (login,)).fetchone()[0]
        _put(conn, order_id, now, author, b2b_entry=entry)
        orders.add_event(conn, order_id, now, author, "field", "Предоплата с баланса B2B-клиента: %s ₽" % ("%.2f" % amount).rstrip("0").rstrip("."))
        conn.commit()
    if (was["way"], was["receiver"], was["full"]) != (way, receiver if way == "card" else "", full):
        orders.add_event(conn, order_id, now, author, "field", "Предоплата: %s%s, %s" % (
            WAYS.get(way, "как получена — не указано"), (", получил: %s" % names(receiver)) if way == "card" else "",
            "полная (= сумма заказа)" if full else "частичная оплата"))
        conn.commit()
    return text


def b2b_entry_amount(conn, was: dict) -> float:
    if not was["b2b_entry"]:
        return -1.0
    row = conn.execute("SELECT amount FROM b2b_money WHERE id = ? AND undone_at = ''", (was["b2b_entry"],)).fetchone()
    return round(float(row[0]), 2) if row else -1.0


def full_sum(conn, order_id: int) -> Optional[float]:
    """The sum «Сумма предоплаты» must have now: the sum of the order for a whole prepayment («Частичная оплата» not ticked), else None."""
    card = orders._row(conn, order_id)
    if not card["prepay"] or not get(conn, order_id)["full"]:
        return None
    return order_sum(conn, order_id)


def follow(conn, order_id: int, now: str, author: str, today: str, receivers: set, names) -> Optional[str]:
    """The positions of an order changed (a person in the card, the chat): a whole prepayment follows the new sum of the order, with its
    row of «Получено на карту» / its payment from the balance (apply with the stored way). The sum 0 (no positions) — left as it was.
    Returns a text for the person or None; a refusal raises PrepayError."""
    total = full_sum(conn, order_id)
    if total is None or total < CENT or abs(float(orders._row(conn, order_id)["prepay_amount"] or 0) - total) < CENT:
        return None
    was = get(conn, order_id)
    return apply(conn, order_id, {"prepay_way": was["way"], "prepay_receiver": was["receiver"]}, now, author, today,
                 receivers | ({was["receiver"]} if was["receiver"] else set()), names)


def debts(conn, ids=None) -> dict:
    """Order → the client's debt of it, ₽ (only > 0): «Частичная оплата» (or a typed sum of the orders before 2026-12-14) below the sum of
    the order, the order open (not issued, not on ОТХ, not returned, not cancelled; deleted orders are not in order_card).
    B2B orders of the catalog are not here: their debt is b2b_money's."""
    where, args = "", []
    if ids is not None:
        ids = [int(i) for i in ids]
        if not ids:
            return {}
        where, args = " AND c.id IN (%s)" % ",".join("?" * len(ids)), ids
    rows = conn.execute(
        "SELECT c.id, c.prepay_amount, COALESCE((SELECT SUM(qty * sale_unit) FROM order_item i WHERE i.order_id = c.id), 0) "
        "FROM order_card c JOIN order_stage s ON s.id = c.stage_id LEFT JOIN order_prepay p ON p.order_id = c.id "
        "WHERE c.prepay = 1 AND COALESCE(p.full, 0) = 0 AND COALESCE(s.role, '') NOT IN (%s)%s"
        % (",".join("?" * len(CLOSED_ROLES)), where), list(CLOSED_ROLES) + args).fetchall()
    from . import b2b_money                          # a B2B order of the catalog: its rest is a debt of «Ждут оплаты» (b2b_money), paid by
    b2b = b2b_money.counted_orders(conn) if rows else set()   # the balance, never cash taken at the issue (ДДС takes no cash of its sale)
    out = {}
    for order_id, paid, total in rows:
        if order_id in b2b:
            continue
        rest = round(float(total or 0) - float(paid or 0), 2)
        if rest >= CENT:
            out[order_id] = rest
    return out


def client_debt(conn, client_id: int) -> dict:
    """{"total", "orders": [{"id", "debt"}]}: the client's debt by his orders (CRM)."""
    ids = [r[0] for r in conn.execute("SELECT order_id FROM client_order WHERE client_id = ?", (int(client_id),))]
    got = debts(conn, ids)
    return {"total": round(sum(got.values()), 2), "orders": [{"id": i, "debt": got[i]} for i in sorted(got)]}


def rub(value) -> str:
    """12 345,5 → «12 345,5» (the sums of the texts: spaces between thousands, no empty kopecks)."""
    text = ("%.2f" % round(float(value or 0), 2)).rstrip("0").rstrip(".")
    whole, _, part = text.partition(".")
    whole = "{:,}".format(int(whole)).replace(",", " ")
    return whole + ("," + part if part else "")


def rests(conn, ids) -> dict:
    """Order → {"prepay", "rest"} for the orders with the client's debt: the line «Предоплата N ₽, остаток M ₽» (the point, the card)."""
    got = debts(conn, ids)
    if not got:
        return {}
    marks = ",".join("?" * len(got))
    paid = dict(conn.execute("SELECT id, prepay_amount FROM order_card WHERE id IN (%s)" % marks, list(got)))
    return {i: {"prepay": round(float(paid.get(i) or 0), 2), "rest": got[i]} for i in got}


def rest_text(conn, order_id: int, rest: float) -> str:
    """Why «Выполнено» waits: the rest is to be confirmed as got from the client."""
    paid = conn.execute("SELECT prepay_amount FROM order_card WHERE id = ?", (int(order_id),)).fetchone()
    return ("Предоплата %s ₽, остаток %s ₽ — подтвердите в окне выдачи, что получили остаток от клиента (в карточке заказа или на «Рабочем "
            "месте»)."
            % (rub(paid[0] if paid else 0), rub(rest)))
