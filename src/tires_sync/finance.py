"""«Аналитика → Финансы» (the owner 2026-11-30, stage 1): the real expenses typed by hand and the money «Получено на карту». The owner and
the partner only (panel/routes_finance).

«Расходы»: a day, an article (the list of DEFAULT_ARTICLES and every article typed before), a sum, a comment, who typed it. A row is
changed or deleted softly (deleted_at), every step in finance_event.

«Получено на карту»: a day, the panel user who got the money, a sum, an order (optional), a comment. With an order (sync_order):
- «Оплачено» is added to the order's comment, nothing erased, never twice (PAID_WORD);
- «Предоплата» is ticked and «Сумма предоплаты, ₽» is the sum got on the card for the order — unless the card holds a sum of its own (one
  that is neither 0 nor the sum the receipts wrote last, MARK_KEY): that sum is kept and the card shows the difference (card_info);
- the order's journal names the receipt.
The other way round, a ticked «Предоплата» never makes a receipt: only the money got on a card is one (no double count)."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from functools import wraps
from typing import List, Optional

from . import orders
from .amounts import parse_amount

DEFAULT_ARTICLES = ("Сервер VPS", "Домен", "Авито — просмотры", "Авито — тариф", "Выплата точкам", "Доставка", "Claude")
MAX_ARTICLE, MAX_COMMENT, MAX_AMOUNT = 60, 500, 10_000_000
PAID_WORD = "Оплачено"
PAID_SEEN = re.compile(r"(?<![\w])(?<!не )оплачено(?![\w])", re.IGNORECASE)     # «Оплачено» already there (not «не оплачено»)
CENT = 0.005


class FinanceError(ValueError):
    """What the person typed cannot be saved; the text says why."""


# ---- checks -----------------------------------------------------------------------------------------------------------------------------

def check_day(value) -> str:
    text = str(value or "").strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise FinanceError("Дата: формат ГГГГ-ММ-ДД.")
    if len(text) != 10 or not date(2020, 1, 1) <= parsed <= date(2100, 1, 1):
        raise FinanceError("Дата вне разумных пределов.")
    return parsed.isoformat()


def check_amount(value) -> float:
    try:
        amount = parse_amount(value)
    except ValueError:
        raise FinanceError("Сумма: нужно число.")
    if amount != amount or not 0 < amount <= MAX_AMOUNT:
        raise FinanceError("Сумма: больше 0 и не больше 10 000 000 ₽.")
    return round(amount, 2)


def check_article(value) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise FinanceError("Статья: выберите из списка или впишите свою.")
    if len(text) > MAX_ARTICLE:
        raise FinanceError("Статья: не длиннее %d знаков." % MAX_ARTICLE)
    return text


def check_comment(value) -> str:
    text = str(value or "").strip()
    if len(text) > MAX_COMMENT:
        raise FinanceError("Комментарий: не длиннее %d знаков." % MAX_COMMENT)
    return text


def _money(value: float) -> str:
    return "{:,.2f}".format(value).rstrip("0").rstrip(".").replace(",", " ") + " ₽"


def _event(conn, now: str, author: str, kind: str, row_id: int, action: str, text: str) -> None:
    conn.execute("INSERT INTO finance_event (at, author, kind, row_id, action, text) VALUES (?,?,?,?,?,?)",
                 (now, author, kind, row_id, action, text))


def list_events(conn, limit: int = 50) -> List[dict]:
    return [{"at": r[0], "author": r[1], "kind": r[2], "row_id": r[3], "action": r[4], "text": r[5]} for r in conn.execute(
        "SELECT at, author, kind, row_id, action, text FROM finance_event ORDER BY id DESC LIMIT ?", (limit,))]


# ---- «Расходы» --------------------------------------------------------------------------------------------------------------------------

def articles(conn) -> List[str]:
    """The articles to choose from: the default ones, then every article typed before (a deleted row's too: it was typed)."""
    own = [r[0] for r in conn.execute("SELECT DISTINCT article FROM finance_expense ORDER BY article")]
    return list(dict.fromkeys(list(DEFAULT_ARTICLES) + own))


EXPENSE_FIELDS = ("id", "day", "article", "amount", "comment", "author", "created_at", "updated_at", "split_to", "payer", "batch_id",
                  "wallet", "order_id", "file_id")


def _expense(conn, row_id) -> dict:
    row = conn.execute("SELECT %s FROM finance_expense WHERE id = ? AND deleted_at = ''" % ", ".join(EXPENSE_FIELDS), (row_id,)).fetchone()
    if row is None:
        raise FinanceError("Такого расхода нет (или он удалён).")
    return dict(zip(EXPENSE_FIELDS, row))


def get_expense(conn, row_id) -> dict:
    return _expense(conn, row_id)


# ---- one write at a time ------------------------------------------------------------------------------------------------------------------

@contextmanager
def write_lock(conn):
    """The write lock for a check and the write that rests on it (2026-12-27: a correction undone while a period was being counted stayed
    in its saved result): taken before anything is read, so «the period is open» stays true until the caller commits. Inside a write
    transaction of the caller nothing is begun. The caller commits; refused — or nothing written — the lock begun here is let go."""
    if conn.in_transaction:
        yield
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as err:
        if "locked" not in str(err):
            raise
        raise FinanceError("Сейчас идёт другая запись (например, закрывается период). Ничего не записано — повторите через минуту.") from None
    before = conn.total_changes
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    if conn.in_transaction and conn.total_changes == before:
        conn.rollback()


def locked(work):
    """`work(conn, …)` whole under write_lock."""
    @wraps(work)
    def under(conn, *args, **kwargs):
        with write_lock(conn):
            return work(conn, *args, **kwargs)
    return under


# ---- closed periods («Раздел прибыли → Закрыть период», finance_split) ------------------------------------------------------------------

def closed_period(conn, day: str) -> Optional[dict]:
    """The closed period the day lies in; None: open."""
    row = conn.execute("SELECT id, start_day, end_day FROM finance_period WHERE start_day <= ? AND end_day >= ? ORDER BY id LIMIT 1",
                       (day, day)).fetchone()
    return {"id": row[0], "start": row[1], "end": row[2]} if row else None


def check_open(conn, *days) -> None:
    """A row of a closed period is never added, changed nor deleted: a correction of a later period fixes it (finance_split)."""
    for day in days:
        found = closed_period(conn, day) if day else None
        if found:
            raise FinanceError("Период %s–%s закрыт: запись с датой %s не меняется. Исправьте корректировкой следующего периода "
                               "(«Раздел прибыли» → «Корректировка»)." % (_ru_day(found["start"]), _ru_day(found["end"]), _ru_day(day)))


def next_open_day(conn, day: str, today: Optional[str] = None) -> Optional[str]:
    """The first day from `day` on that lies in no closed period (the periods closed one after the other are skipped); None: none up to
    `today`. The one place «отнести к первому открытому дню» is counted (point_payouts, the guards of the sales and the payments)."""
    found = closed_period(conn, day)
    if not found:
        return day
    nxt = day
    for _ in range(400):
        nxt = (date.fromisoformat(found["end"]) + timedelta(days=1)).isoformat()
        found = closed_period(conn, nxt)
        if not found:
            break
    if today and nxt > today[:10]:
        return None
    return nxt


def closed_text(conn, day: str, what: str, today: Optional[str] = None, fix: str = "") -> Optional[str]:
    """The one refusal of a change of money dated in a closed period (the owner: a closed period never changes, a correction of the next
    one fixes it): None — the day is open. `what` — the action («сторно продажи»), `fix` — how to fix it instead (default: the correction
    of «Раздел прибыли»); the first open day is named."""
    found = closed_period(conn, day) if day else None
    if not found:
        return None
    nxt = next_open_day(conn, day, today)
    return "Период %s–%s закрыт: %s с датой %s нельзя — закрытые цифры не меняются. %s%s" % (
        _ru_day(found["start"]), _ru_day(found["end"]), what, _ru_day(day),
        fix or "Исправьте корректировкой следующего периода («Раздел прибыли» → «Корректировка»).",
        " Первый открытый день — %s." % _ru_day(nxt) if nxt else " Открытого дня до сегодняшнего нет.")


def check_open_day(conn, day: str, what: str, today: Optional[str] = None, fix: str = "") -> None:
    """closed_text as a refusal (FinanceError)."""
    text = closed_text(conn, day, what, today, fix)
    if text:
        raise FinanceError(text)


def _split_fields(conn, split_to, payer) -> dict:
    """«Чей расход» and «Кто платил» of a row (optional; finance_split checks them by its settings)."""
    from . import finance_split
    return {"split_to": finance_split.check_split_to(conn, split_to), "payer": finance_split.check_member(conn, payer)}


def _wallet_fields(conn, wallet, payer) -> dict:
    """«Откуда деньги» (finance_ledger, a wallet) and «Кто платил»: a wallet of a participant's own money names him the payer; another
    wallet (his money given for the expenses, the points' cash, the supplier) names nobody; no wallet: «Кто платил» as before."""
    from . import finance_ledger
    wallet = finance_ledger.check_wallet(conn, wallet, spend=True) if wallet else ""
    if wallet:
        return {"wallet": wallet, "payer": finance_ledger.member_of(wallet) if wallet.startswith(finance_ledger.OWN) else None}
    from . import finance_split
    return {"wallet": "", "payer": finance_split.check_member(conn, payer)}


def _expense_text(e: dict, conn=None) -> str:
    extra = ""
    if conn is not None and (e.get("split_to") or e.get("payer") or e.get("wallet")):
        from . import finance_split
        extra = finance_split.expense_note(conn, e)
    if e.get("order_id"):
        extra += " · заказ №%d" % e["order_id"]
    if e.get("file_id"):
        extra += " · чек"
    return "%s · %s · %s%s%s" % (e["day"], e["article"], _money(e["amount"]), (" · " + e["comment"]) if e["comment"] else "", extra)


def add_expense(conn, day, article, amount, comment, now: str, author: str, split_to="", payer=None, batch_id=None, wallet="",
                order=None, file_id=None) -> int:
    row = {"day": check_day(day), "article": check_article(article), "amount": check_amount(amount), "comment": check_comment(comment)}
    row.update(_split_fields(conn, split_to, None))
    row.update(_wallet_fields(conn, wallet, payer))
    row["order_id"], row["file_id"] = check_order(conn, order), (int(file_id) if file_id else None)
    check_open(conn, row["day"])
    cur = conn.execute("INSERT INTO finance_expense (day, article, amount, comment, author, created_at, updated_at, split_to, payer, batch_id, "
                       "wallet, order_id, file_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (row["day"], row["article"], row["amount"], row["comment"], author, now, now, row["split_to"], row["payer"], batch_id,
                        row["wallet"], row["order_id"], row["file_id"]))
    _event(conn, now, author, "expense", cur.lastrowid, "add", ("Расход (импорт №%d): " % batch_id if batch_id else "Расход: ")
           + _expense_text(row, conn))
    return cur.lastrowid


KEEP = object()


def update_expense(conn, row_id, day, article, amount, comment, now: str, author: str, split_to=None, payer=None, wallet=None,
                   order=KEEP, file_id=KEEP) -> bool:
    """`split_to` / `payer` / `wallet` None, `order` / `file_id` KEEP: kept as they are (a form without the columns). A wallet given
    ('' too) replaces «Кто платил» (`payer` is then read only with no wallet)."""
    old = _expense(conn, row_id)
    new = {"day": check_day(day), "article": check_article(article), "amount": check_amount(amount), "comment": check_comment(comment)}
    new.update(_split_fields(conn, old["split_to"] if split_to is None else split_to, None))
    if wallet is None:
        new.update(_wallet_fields(conn, old["wallet"], old["payer"] if payer is None else payer))
    else:
        new.update(_wallet_fields(conn, wallet, payer if payer is not None else None))
    new["order_id"] = old["order_id"] if order is KEEP else check_order(conn, order)
    new["file_id"] = old["file_id"] if file_id is KEEP else (int(file_id) if file_id else None)
    if all(old[k] == v for k, v in new.items()):
        return False
    check_open(conn, old["day"], new["day"])
    conn.execute("UPDATE finance_expense SET day = ?, article = ?, amount = ?, comment = ?, split_to = ?, payer = ?, wallet = ?, order_id = ?, "
                 "file_id = ?, updated_at = ? WHERE id = ?",
                 (new["day"], new["article"], new["amount"], new["comment"], new["split_to"], new["payer"], new["wallet"], new["order_id"],
                  new["file_id"], now, row_id))
    _event(conn, now, author, "expense", row_id, "edit", "Расход изменён: было %s → стало %s" % (_expense_text(old, conn), _expense_text(new, conn)))
    return True


def delete_expense(conn, row_id, now: str, author: str) -> None:
    old = _expense(conn, row_id)
    check_open(conn, old["day"])
    conn.execute("UPDATE finance_expense SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row_id))
    check_open(conn, old["day"])                    # again, the write lock is ours now: closed while this write waited — refused
    _event(conn, now, author, "expense", row_id, "delete", "Расход удалён: " + _expense_text(old, conn))


def list_expenses(conn, start: str, end: str, article: str = "") -> List[dict]:
    query = "SELECT %s FROM finance_expense WHERE deleted_at = '' AND day BETWEEN ? AND ?" % ", ".join(EXPENSE_FIELDS)
    args = [start, end]
    if article:
        query += " AND article = ?"
        args.append(article)
    return [dict(zip(EXPENSE_FIELDS, r)) for r in conn.execute(query + " ORDER BY day DESC, id DESC", args)]


def totals_by(rows: List[dict], key: str) -> List[dict]:
    """[{"name", "count", "amount"}] of the rows by `key`, the largest first."""
    found = {}
    for r in rows:
        got = found.setdefault(r[key], {"name": r[key], "count": 0, "amount": 0.0})
        got["count"] += 1
        got["amount"] = round(got["amount"] + r["amount"], 2)
    return sorted(found.values(), key=lambda t: (-t["amount"], t["name"]))


# ---- «Получено на карту» ---------------------------------------------------------------------------------------------------------------

RECEIPT_FIELDS = ("id", "day", "receiver", "amount", "order_id", "comment", "author", "created_at", "updated_at")


def _receipt(conn, row_id) -> dict:
    row = conn.execute("SELECT %s FROM finance_card_receipt WHERE id = ? AND deleted_at = ''" % ", ".join(RECEIPT_FIELDS), (row_id,)).fetchone()
    if row is None:
        raise FinanceError("Такой записи нет (или она удалена).")
    return dict(zip(RECEIPT_FIELDS, row))


def get_receipt(conn, row_id) -> dict:
    return _receipt(conn, row_id)


def check_order(conn, value) -> Optional[int]:
    """The order of a receipt: its number in the panel («123» or «№123»); empty: none."""
    text = str(value or "").strip().lstrip("№").strip()
    if not text:
        return None
    if not (text.isascii() and text.isdigit()):
        raise FinanceError("Заказ: номер заказа в панели (цифры).")
    if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (int(text),)).fetchone() is None:
        raise FinanceError("Заказа №%s в панели нет." % text)
    return int(text)


def order_total(conn, order_id) -> float:
    """What was got on cards for the order (the rows not deleted), less what was given back to the client of it («Вернули клиенту»,
    2026-12-16: no longer the order's money) — of merged orders, its part of the group's refunds (money_refund.allocated, variant «а»)."""
    row = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (order_id,)).fetchone()
    from . import money_refund
    back = sum(money_refund.allocated(conn, int(order_id)).values()) if order_id not in (None, "") else 0.0
    return round(max(0.0, (row[0] or 0.0) - back), 2)


def _receipt_text(conn, r: dict, names) -> str:
    return "%s · %s · %s%s%s" % (r["day"], names(r["receiver"]), _money(r["amount"]),
                                 (" · заказ №%d" % r["order_id"]) if r["order_id"] else "", (" · " + r["comment"]) if r["comment"] else "")


def _paid_comment(comment: str) -> Optional[str]:
    """The comment with «Оплачено» added at its end; None: it is there already, or the comment has no room for it."""
    comment = str(comment or "")
    if PAID_SEEN.search(comment):
        return None
    text = (comment.rstrip() + "\n" + PAID_WORD) if comment.strip() else PAID_WORD
    return text if len(text) <= orders.MAX_COMMENT else None


MARK_KEY = "finance_prepay:%d"      # app_state: {"amount", "ticked"} — the prepay sum the receipts wrote to the card, and the tick they set
FULL_TEXT = "«Оплачено» не дописано: комментарий заполнен до предела"


def _mark(conn, order_id: int) -> Optional[dict]:
    import json
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (MARK_KEY % order_id,)).fetchone()
    try:
        value = json.loads(row[0]) if row else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _set_mark(conn, order_id: int, value: Optional[dict]) -> None:
    import json
    if value is None:
        conn.execute("DELETE FROM app_state WHERE key = ?", (MARK_KEY % order_id,))
    else:
        conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (MARK_KEY % order_id, json.dumps(value)))


def sync_order(conn, order_id: int, now: str, author: str, add_paid: bool = True) -> dict:
    """The card of the order after its receipts changed (called after the write, inside its transaction).
    «Сумма предоплаты» follows the receipts while it is 0 or exactly the sum the receipts wrote last (MARK_KEY); any other sum is the card's
    own and is kept (the difference is shown) — a sum typed by hand that happens to equal the receipts too. The tick is set while there is
    money; when no money is left, the sum the receipts wrote goes back to none, the tick too if they set it.
    `add_paid`: «Оплачено» is added to the comment (once). Returns {"changed": [...], "own": bool, "full": bool}."""
    card = orders._row(conn, order_id)
    total = order_total(conn, order_id)
    had = float(card["prepay_amount"] or 0)
    mark = _mark(conn, order_id)
    ours = had < CENT or (mark is not None and abs(had - float(mark.get("amount") or 0)) < CENT)
    ticked = bool(mark and mark.get("ticked")) if had >= CENT else not card["prepay"]
    changes, new_mark = {}, mark
    if total > 0:
        if ours:
            if abs(had - total) >= CENT:
                changes["prepay_amount"] = "%.2f" % total
            new_mark = {"amount": total, "ticked": ticked or not card["prepay"]}
        if not card["prepay"]:
            changes["prepay"] = "1"
    elif ours and had >= CENT:                                         # the receipts made the sum and none is left
        if ticked or not card["prepay"]:
            changes.update(prepay="", prepay_amount="")
        else:                                                          # the box was the manager's: it needs its sum, a person decides
            orders.add_event(conn, order_id, now, author, "field", "Записей «на карту» не осталось: сумма предоплаты %s осталась, проверьте" % _money(had))
        new_mark = None                                                # a tick of the manager's own stays with the sum (a ticked box needs it)
    full = False
    if add_paid and total > 0:
        text = _paid_comment(card["comment"])
        if text is not None:
            changes["comment"] = text
        elif not PAID_SEEN.search(card["comment"] or ""):
            full = True
    changed = orders.update_card(conn, order_id, changes, now, author, commit=False) if changes else []
    if new_mark != mark:
        _set_mark(conn, order_id, new_mark)
    if full and not conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND text = ? LIMIT 1", (order_id, FULL_TEXT)).fetchone():
        orders.add_event(conn, order_id, now, author, "field", FULL_TEXT)
    return {"changed": changed, "own": not ours and total > 0 and abs(had - total) >= CENT, "full": full}


def add_receipt(conn, day, receiver, amount, order, comment, now: str, author: str, staff: set, names, add_paid: bool = True) -> dict:
    """A row of «Получено на карту»; with an order, its card follows (sync_order). `staff`: the logins that may be named as receiver;
    `names(login)`: how a person is shown. Saved by the caller."""
    receiver = str(receiver or "").strip()
    if receiver not in staff:
        raise FinanceError("Кто получил: выберите из списка получателей.")
    row = {"day": check_day(day), "receiver": receiver, "amount": check_amount(amount), "order_id": check_order(conn, order),
           "comment": check_comment(comment)}
    check_open(conn, row["day"])
    cur = conn.execute("INSERT INTO finance_card_receipt (day, receiver, amount, order_id, comment, author, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?)", (row["day"], receiver, row["amount"], row["order_id"], row["comment"], author, now, now))
    _event(conn, now, author, "receipt", cur.lastrowid, "add", "Получено на карту: " + _receipt_text(conn, row, names))
    result = {"id": cur.lastrowid, "own": False, "full": False}
    if row["order_id"]:
        orders.add_event(conn, row["order_id"], now, author, "field", "Получено на карту: %s (%s, %s), запись №%d в «Финансах»" % (
            _money(row["amount"]), names(receiver), _ru_day(row["day"]), cur.lastrowid))
        result.update({k: v for k, v in sync_order(conn, row["order_id"], now, author, add_paid=add_paid).items() if k in ("own", "full")})
    return result


def update_receipt(conn, row_id, day, receiver, amount, order, comment, now: str, author: str, staff: set, names) -> dict:
    old = _receipt(conn, row_id)
    receiver = str(receiver or "").strip()
    if receiver not in staff | {old["receiver"]}:
        raise FinanceError("Кто получил: выберите из списка получателей.")
    new = {"day": check_day(day), "receiver": receiver, "amount": check_amount(amount), "order_id": check_order(conn, order),
           "comment": check_comment(comment)}
    if all(old[k] == v for k, v in new.items()):
        return {"changed": False, "own": False, "full": False}
    check_open(conn, old["day"], new["day"])
    touched = [o for o in dict.fromkeys((old["order_id"], new["order_id"])) if o]
    conn.execute("UPDATE finance_card_receipt SET day = ?, receiver = ?, amount = ?, order_id = ?, comment = ?, updated_at = ? WHERE id = ?",
                 (new["day"], receiver, new["amount"], new["order_id"], new["comment"], now, row_id))
    if old["order_id"]:
        from . import money_refund                       # «Вернули клиенту» (2026-12-16): never less on the card than given back
        money_refund.check_covered(conn, old["order_id"], old["receiver"])
    _event(conn, now, author, "receipt", row_id, "edit", "Запись «на карту» изменена: было %s → стало %s" % (
        _receipt_text(conn, old, names), _receipt_text(conn, new, names)))
    result = {"changed": True, "own": False, "full": False}
    for o in touched:
        orders.add_event(conn, o, now, author, "field", "Запись №%d «Получено на карту» изменена: стало %s" % (row_id, _receipt_text(conn, new, names)))
        got = sync_order(conn, o, now, author, add_paid=(o == new["order_id"]))
        result["own"] = result["own"] or got["own"]
        result["full"] = result["full"] or got["full"]
    return result


def delete_receipt(conn, row_id, now: str, author: str, names) -> None:
    """Soft: the row stays with deleted_at. The order's sum follows (sync_order); «Оплачено» of its comment stays (nothing is erased)."""
    old = _receipt(conn, row_id)
    check_open(conn, old["day"])
    conn.execute("UPDATE finance_card_receipt SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row_id))
    check_open(conn, old["day"])                    # again, the write lock is ours now: closed while this write waited — refused
    if old["order_id"]:
        from . import money_refund                       # «Вернули клиенту» (2026-12-16): never less on the card than given back
        money_refund.check_covered(conn, old["order_id"], old["receiver"])
    _event(conn, now, author, "receipt", row_id, "delete", "Запись «на карту» удалена: " + _receipt_text(conn, old, names))
    if old["order_id"]:
        orders.add_event(conn, old["order_id"], now, author, "field", "Запись №%d «Получено на карту» удалена (%s)" % (row_id, _money(old["amount"])))
        sync_order(conn, old["order_id"], now, author, add_paid=False)


def list_receipts(conn, start: str, end: str, receiver: str = "") -> List[dict]:
    query = "SELECT %s FROM finance_card_receipt WHERE deleted_at = '' AND day BETWEEN ? AND ?" % ", ".join(RECEIPT_FIELDS)
    args = [start, end]
    if receiver:                                                        # one key or several (a receiver and those merged into it)
        keys = [receiver] if isinstance(receiver, str) else list(receiver)
        query += " AND receiver IN (%s)" % ", ".join("?" * len(keys))
        args.extend(keys)
    rows = [dict(zip(RECEIPT_FIELDS, r)) for r in conn.execute(query + " ORDER BY day DESC, id DESC", args)]
    cards = {}
    ids = sorted({r["order_id"] for r in rows if r["order_id"]})
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        for cid, number, client, amount in conn.execute(
                "SELECT id, webmim_number, client_name, prepay_amount FROM order_card WHERE id IN (%s)" % ",".join("?" * len(part)), part):
            cards[cid] = {"number": number, "client": client, "prepay_amount": float(amount or 0), "total": order_total(conn, cid)}
    for r in rows:
        card = cards.get(r["order_id"])
        r["card"] = card
        r["mismatch"] = bool(card) and abs(card["prepay_amount"] - card["total"]) >= CENT
    return rows


def card_info(conn, order_id) -> Optional[dict]:
    """For the order's card: {"total", "rows": [{"id", "amount", "receiver", "day"}], "mismatch"}; None without receipts."""
    rows = [dict(zip(("id", "amount", "receiver", "day"), r)) for r in conn.execute(
        "SELECT id, amount, receiver, day FROM finance_card_receipt WHERE order_id = ? AND deleted_at = '' ORDER BY day, id", (order_id,))]
    if not rows:
        return None
    total = round(sum(r["amount"] for r in rows), 2)
    row = conn.execute("SELECT prepay_amount FROM order_card WHERE id = ?", (order_id,)).fetchone()
    prepay = float(row[0] or 0) if row else 0.0
    return {"total": total, "rows": rows, "prepay": prepay, "mismatch": abs(prepay - order_total(conn, order_id)) >= CENT}   # less «Вернули клиенту»


def find_orders(conn, text: str, limit: int = 10) -> List[dict]:
    """«Найти заказ» of the form: by the number in the panel, the number of WebMIM, the client's name or phone."""
    text = " ".join(str(text or "").split())
    if not text:
        return []
    like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    digits = re.sub(r"\D", "", text)
    number = text.lstrip("№").strip()
    rows = conn.execute(
        "SELECT id, webmim_number, client_name, client_phone, prepay_amount FROM order_card WHERE id = ? OR webmim_number = ? "
        "OR client_name LIKE ? ESCAPE '\\' OR (? != '' AND length(?) >= 4 AND replace(replace(replace(replace(client_phone, ' ', ''), '-', ''), '(', ''), ')', '') LIKE ?) "
        "ORDER BY id DESC LIMIT ?",
        (int(number) if number.isascii() and number.isdigit() else -1, number, like, digits, digits, "%" + digits + "%", limit))
    return [{"id": r[0], "number": r[1], "client": r[2], "phone": r[3], "prepay_amount": float(r[4] or 0)} for r in rows]


def _ru_day(iso: str) -> str:
    return "%s.%s.%s" % (iso[8:10], iso[5:7], iso[:4]) if len(iso) == 10 else iso
