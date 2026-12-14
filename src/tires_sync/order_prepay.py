"""«Предоплата» of the order's card: who and how got it, «Оплачен полностью», «Списать КМ при выдаче» (the owner 2026-12-12).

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

«Оплачен полностью»: the prepayment is the sum of the order (written into «Сумма предоплаты» on every save): at the sale no money comes.
«Списать КМ при выдаче»: when the order enters «Выполнено» / «Отправлен в ТК» (order_autosale, once a stay), «Коды маркировки списаны» is
set by km_mark.apply — the function of «Отметить списание КМ», with its journal — never at the prepayment itself (the tyres are not sold)."""
from __future__ import annotations

import logging
from typing import Optional

from . import orders

log = logging.getLogger("tires_sync.orders")

WAYS = {"card": "Перевод на карту", "cash": "Наличные — оставил на точке", "balance": "С баланса B2B-клиента"}
RECEIPT_COMMENT = "предоплата из карточки заказа"
KM_EVENT = "Коды маркировки списаны автоматически: заказ с предоплатой, отмечено «Списать КМ при выдаче»"
CENT = 0.005


class PrepayError(orders.OrderError):
    """A refused choice; the text is for the person."""


def get(conn, order_id: int) -> dict:
    row = conn.execute("SELECT way, receiver, receipt_id, b2b_entry, full, km_auto FROM order_prepay WHERE order_id = ?", (order_id,)).fetchone()
    if row is None:
        return {"way": "", "receiver": "", "receipt_id": None, "b2b_entry": None, "full": False, "km_auto": False}
    return {"way": row[0], "receiver": row[1], "receipt_id": row[2], "b2b_entry": row[3], "full": bool(row[4]), "km_auto": bool(row[5])}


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


def apply(conn, order_id: int, form, now: str, author: str, today: str, receivers: set, names) -> Optional[str]:
    """After the card's fields are saved (committed): the way, the receiver, the two options of `form` (prepay_way, prepay_receiver,
    prepay_full, prepay_km). Commits. Returns a text for the person or None; a refusal raises PrepayError (nothing of it is kept)."""
    from . import b2b_money, finance
    card = orders._row(conn, order_id)
    was = get(conn, order_id)
    way = str(form.get("prepay_way") or "").strip()
    receiver = str(form.get("prepay_receiver") or "").strip()
    full = str(form.get("prepay_full") or "") == "1"
    km_auto = str(form.get("prepay_km") or "") == "1"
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
        if was != get(conn, order_id) or was["way"] or was["full"] or was["km_auto"]:
            _put(conn, order_id, now, author, way="", receiver="", full=0, km_auto=0)
            conn.commit()
        return None
    text = None
    if full:
        total = order_sum(conn, order_id)
        if total < CENT:
            raise PrepayError("«Оплачен полностью»: в заказе нет позиций с ценой продажи.")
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
        others = conn.execute("SELECT COUNT(*) FROM finance_card_receipt WHERE order_id = ? AND deleted_at = '' AND id != ?",
                              (order_id, was["receipt_id"] or 0)).fetchone()[0]
        if others:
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
        elif mine["receiver"] != receiver or abs(mine["amount"] - amount) >= CENT:
            finance.update_receipt(conn, mine["id"], mine["day"], receiver, "%.2f" % amount, str(order_id), mine["comment"], now, author,
                                   receivers | {receiver}, names)
    elif receiver and way != "card":
        receiver = ""
    _put(conn, order_id, now, author, way=way, receiver=receiver if way == "card" else "", full=int(full), km_auto=int(km_auto))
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
    if (was["way"], was["receiver"], was["full"], was["km_auto"]) != (way, receiver if way == "card" else "", full, km_auto):
        orders.add_event(conn, order_id, now, author, "field", "Предоплата: %s%s%s%s" % (
            WAYS.get(way, "как получена — не указано"), (", получил: %s" % names(receiver)) if way == "card" else "",
            ", оплачен полностью" if full else "", ", списать КМ при выдаче" if km_auto else ""))
        conn.commit()
    return text


def b2b_entry_amount(conn, was: dict) -> float:
    if not was["b2b_entry"]:
        return -1.0
    row = conn.execute("SELECT amount FROM b2b_money WHERE id = ? AND undone_at = ''", (was["b2b_entry"],)).fetchone()
    return round(float(row[0]), 2) if row else -1.0


def km_on_sold(conn, order_id: int, now: str) -> bool:
    """The order entered «Выполнено» / «Отправлен в ТК» (order_autosale, once a stay): «Списать КМ при выдаче» marks the codes by the
    function of «Отметить списание КМ». Never raises; True — marked now."""
    try:
        if not get(conn, order_id)["km_auto"]:
            return False
        card = orders._row(conn, order_id)
        if card["codes_written_off_at"] or not card["prepay"]:
            return False
        from . import km_mark
        got = km_mark.apply(conn, [order_id], now[:10], now, "система", event=KM_EVENT)
        return bool(got["marked"])
    except orders.OrderError:                                       # not markable (a record of storage …): left to the people
        conn.rollback()
        return False
    except Exception:                                               # noqa: BLE001 - the move stands whatever happens here
        conn.rollback()
        log.exception("the automatic KM mark of order %s", order_id)
        return False
