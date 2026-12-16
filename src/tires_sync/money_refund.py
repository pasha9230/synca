"""«Вернули клиенту» (the owner 2026-12-16, memory/decisions.md): the client's money taken on a card («Получено на карту» tied to an order)
for an order then cancelled, deleted or returned to the supplier — or more than the order sold for (a partial sale) — given back to the
client.

- Who gave it back: the one who took it on his card (by default) — his debt to Касса lessens («Должны кассе», money_cash.debtors; «на
  руках» of «Деление прибыли», finance_split); or Касса — Касса lessens, his debt stays. A receiver whose card is Касса (the holder of the
  assets, a card bound to «Общая касса») always gives back from Касса. A B2B partner «Пункт выдачи» is not here (its cash: b2b_cash).
- In ДДС it is the client's money going back: a row «Вернули клиенту» of the kind «приход» with a sum below 0 from the wallet the transfer
  lies in (finance_ledger.entries) — no expense of the business, never in the profit nor in the split's shares. The transfers of an order
  are counted less what was given back (finance_dds._receipts): an order sold later is not taken as paid by money given back.
- How much: the transfers of the order (from «Считать с» of ДДС; those of the orders merged into it with it) − what its live sales took (the
  sum of the sales, at most the transfers) − what was given back already; of one receiver — never more than he took less what he gave back.
  An order still in work gives nothing back here; «На ОТХ», «Согласование возврата», «На возврат» are not in work (the owner 2026-12-16).
- The day: not after today, not before «Считать с», not in a closed period (finance.check_open). «Отменить» while the period is open.
The function «cash_refund» of «Роли и права» (the administrator by default), as «Сдал в кассу». Nothing written before is rewritten."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import finance
from .finance import _event, _money, _ru_day, check_amount, check_comment, check_day
from .money_cash import CENT, CashError

ARTICLE = "Вернули клиенту"
FIELDS = ("id", "day", "order_id", "receiver", "from_kassa", "amount", "comment", "author", "created_at", "deleted_at", "deleted_by", "prepay_was")
# the stages whose client's money may be given back; «На ОТХ», «Согласование возврата», «На возврат» — until «Вернули поставщику» too, when
# the client paid (the owner 2026-12-16)
STAGES = {"cancel": "отменён", "return": "вернули поставщику", "oth": "на ОТХ", "return_agree": "на согласовании возврата",
          "return_given": "на возврате"}


def refunds(conn, start: str = "2000-01-01", end: str = "2100-01-01", with_deleted: bool = False) -> List[dict]:
    rows = conn.execute("SELECT %s FROM money_refund WHERE day BETWEEN ? AND ?%s ORDER BY day, id" % (
        ", ".join(FIELDS), "" if with_deleted else " AND deleted_at = ''"), (start, end))
    return [dict(zip(FIELDS, r)) for r in rows]


def by_order(conn) -> Dict[int, float]:
    """For finance_dds._receipts: the order (as stored: the one the transfers count with) → what was given back of its transfers."""
    out: Dict[int, float] = {}
    for order_id, amount in conn.execute("SELECT order_id, amount FROM money_refund WHERE deleted_at = ''"):
        out[int(order_id)] = out.get(int(order_id), 0.0) + float(amount)
    return out


def by_receiver(conn, start: str, end: str, skip) -> Dict[str, float]:
    """For «На руках» of «Деление прибыли»: what each receiver gave back himself (not from Касса) in the period (`skip`: days not counted)."""
    out: Dict[str, float] = {}
    for r in refunds(conn, start, end):
        if not r["from_kassa"] and not skip(r["day"]):
            out[r["receiver"]] = out.get(r["receiver"], 0.0) + float(r["amount"])
    return out


def _stage_of(conn, order_ids) -> Dict[int, str]:
    """Order → the code of its stage; an order not in the base (in «Удалённые») is missing."""
    if not order_ids:
        return {}
    ids = sorted(order_ids)
    rows = conn.execute("SELECT c.id, COALESCE(s.code, '') FROM order_card c LEFT JOIN order_stage s ON s.id = c.stage_id WHERE c.id IN (%s)"
                        % ",".join("?" * len(ids)), ids)
    return {int(r[0]): r[1] for r in rows}


def open_sums(conn, main_login: str = "owner", order_id: Optional[int] = None, group: str = "") -> List[dict]:
    """What may be given back now: [{order_id, receiver (the key of «Получено на карту»), group, label, kind (money_cash.roles: "kassa" /
    "point" / "person"), why (deleted / cancelled / returned / sold for less), took, sold (what the sales took of the order's transfers),
    refunded, left (of the order), available (of this receiver: ≤ left)}] — of one order or of one receiver's group (the row of «Должны
    кассе»), the biggest first. Reads only."""
    from . import finance_dds, money_cash
    cfg = money_cash.settings(conn)
    sources = finance_dds._sources(conn)
    found = money_cash.roles(conn, main_login)
    took: Dict[int, Dict[str, float]] = {}
    for oid, receiver, amount in conn.execute("SELECT order_id, receiver, amount FROM finance_card_receipt WHERE deleted_at = '' AND order_id IS NOT NULL "
                                              "AND day >= ?", (cfg["start"],)):
        target = sources.get(int(oid), int(oid))
        if order_id is not None and target != int(order_id):
            continue
        took.setdefault(target, {})
        took[target][receiver] = took[target].get(receiver, 0.0) + float(amount)
    if not took:
        return []
    back: Dict[int, Dict[str, float]] = {}
    for r in refunds(conn):
        target = sources.get(int(r["order_id"]), int(r["order_id"]))
        back.setdefault(target, {})
        back[target][r["receiver"]] = back[target].get(r["receiver"], 0.0) + float(r["amount"])
    sold = finance_dds._orders(conn, dict(finance_dds.settings(conn), auto_from="2000-01-01"))
    from . import order_partial
    rests = order_partial.origins(conn)                          # a rest of a partial issue → its first order
    rest_stage = _stage_of(conn, set(rests))
    busy = {first for rest, first in rests.items() if rest in rest_stage and rest_stage[rest] not in ("done", "shipped", *STAGES)}
    stages = _stage_of(conn, set(took))
    out = []
    for target, per in sorted(took.items()):
        revenue = round(sold[target]["revenue"], 2) if target in sold else 0.0
        if target not in stages:
            why = "заказ удалён"
        elif stages[target] in STAGES:
            why = "заказ " + STAGES[stages[target]]
        elif revenue >= CENT and target not in busy:            # a rest of its partial issue in work: the excess may be its prepayment
            why = "продано на %s" % _money(revenue)
        else:
            continue                                             # an order in work: its money is still its prepayment
        total = round(sum(per.values()), 2)
        covered = round(min(total, revenue), 2)
        given = back.get(target, {})
        left = round(total - covered - sum(given.values()), 2)
        if left < CENT:
            continue
        for receiver, amount in sorted(per.items()):
            role = money_cash._receiver_role(found, receiver)
            if role["kind"] == "b2b" or (group and role["key"] != group and receiver != group):
                continue
            mine = round(min(amount - given.get(receiver, 0.0), left), 2)
            if mine < CENT:
                continue
            out.append({"order_id": target, "receiver": receiver, "group": role["key"], "label": role["label"], "kind": role["kind"],
                        "why": why, "took": round(amount, 2), "sold": covered, "refunded": round(given.get(receiver, 0.0), 2),
                        "left": left, "available": mine})
    return sorted(out, key=lambda x: (-x["available"], x["order_id"]))


def check_covered(conn, order_id, receiver: str) -> None:
    """After a transfer of «Получено на карту» is changed or deleted (finance.update_receipt / delete_receipt): what the receiver still has
    on the card for the order (and the orders merged into it, from «Считать с») is never below what he gave back — else refused."""
    from . import finance_dds, money_cash
    sources = finance_dds._sources(conn)
    target = sources.get(int(order_id), int(order_id))
    ids = [o for o, t in sources.items() if t == target] + [target]
    marks = ",".join("?" * len(ids))
    back = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM money_refund WHERE deleted_at = '' AND receiver = ? AND order_id IN (%s)"
                              % marks, [receiver] + ids).fetchone()[0])
    if back < CENT:
        return
    took = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE deleted_at = '' AND receiver = ? AND day >= ? "
                              "AND order_id IN (%s)" % marks, [receiver, money_cash.settings(conn)["start"]] + ids).fetchone()[0])
    if took < back - CENT:
        raise CashError("По заказу №%d отмечено «Вернули клиенту» %s: на карте останется меньше. Сначала отмените «Вернули клиенту» "
                        "(«Финансы → Деньги»)." % (target, _money(back)))


def available(conn, order_id: int, receiver: str, main_login: str = "owner") -> Optional[dict]:
    return next((x for x in open_sums(conn, main_login, order_id=int(order_id)) if x["receiver"] == receiver), None)


def preview(conn, order_id, receiver, amount, from_kassa, main_login: str = "owner") -> dict:
    """«Было → станет»: {"who", "what" ("долг кассе" / "касса"), "was", "will"} — the debt of the receiver to Касса, or Касса (today)."""
    from . import money_cash
    item = available(conn, int(order_id), str(receiver), main_login)
    if item is None:
        raise CashError("По этому заказу нечего возвращать: деньги уже засчитаны в продажу или возвращены.")
    value = check_amount(amount)
    if value > item["available"] + CENT:
        raise CashError("Больше, чем можно вернуть: %s." % _money(item["available"]))
    kassa_side = bool(from_kassa) or item["kind"] == "kassa"
    if kassa_side:
        k = money_cash.settings(conn)
        now = money_cash.kassa(conn, k["start"], "2100-01-01", "", main_login)["after"]
        return {"who": "Касса", "what": "в кассе", "was": now, "will": round(now - value, 2), "item": item, "from_kassa": True}
    was = money_cash.owed_of(conn, item["group"], "2100-01-01", main_login)
    return {"who": item["label"], "what": "долг кассе", "was": was, "will": round(was - value, 2), "item": item, "from_kassa": False}


def check_refund_day(conn, day, today: str, cfg: Optional[dict] = None) -> str:
    """Not after today, not before «Считать с», not in a closed period (the same words as «Сдал в кассу»)."""
    from . import money_cash
    cfg = cfg or money_cash.settings(conn)
    day = check_day(day)
    if day > today[:10]:
        raise CashError("Дата: не позже сегодняшнего дня.")
    if day < cfg["start"]:
        raise CashError("Дата: учёт денег начинается с %s." % _ru_day(cfg["start"]))
    finance.check_open(conn, day)
    return day


def add_refund(conn, order_id, receiver, day, amount, from_kassa, comment, now: str, author: str, today: str, main_login: str = "owner") -> int:
    """«Вернули клиенту»: never more than may be given back (open_sums), never a day after today, before the counting starts or in a
    closed period. Not committed: the caller commits."""
    from . import money_cash
    cfg = money_cash.settings(conn)
    try:
        oid = int(str(order_id).strip().lstrip("№"))
    except ValueError:
        raise CashError("Заказ: нужен номер.") from None
    key = str(receiver or "").strip()
    day = check_refund_day(conn, day, today, cfg)
    value = check_amount(amount)
    note = check_comment(comment)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                       # counted and written under one lock: a double press never twice
    try:
        check_refund_day(conn, day, today, cfg)           # again under the lock: a period closed meanwhile refuses
        item = available(conn, oid, key, main_login)
        if item is None:
            raise CashError("По заказу №%d нечего возвращать от этого получателя: деньги засчитаны в продажу, уже возвращены или заказ ещё в работе."
                            % oid)
        if value > item["available"] + CENT:
            raise CashError("Больше, чем можно вернуть: %s." % _money(item["available"]))
        kassa_side = bool(from_kassa) or item["kind"] == "kassa"
        was = _prepay_take(conn, oid, value, now, author)
        cur = conn.execute("INSERT INTO money_refund (day, order_id, receiver, from_kassa, amount, comment, author, created_at, prepay_was) "
                           "VALUES (?,?,?,?,?,?,?,?,?)", (day, oid, key, 1 if kassa_side else 0, value, note, author, now,
                                                          json.dumps(was, ensure_ascii=False) if was else ""))
        text = "Вернули клиенту: заказ №%d — %s, %s, %s%s" % (oid, _money(value), _ru_day(day), "из кассы" if kassa_side else "вернул(а) " + item["label"],
                                                             (" · " + note) if note else "")
        _event(conn, now, author, "money", cur.lastrowid, "refund", text)
        if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (oid,)).fetchone():
            from . import orders
            orders.add_event(conn, oid, now, author, "edit", text)
        return int(cur.lastrowid)
    except BaseException:
        conn.rollback()
        raise


def cancel_refund(conn, row_id, now: str, author: str) -> dict:
    """«Отменить»: the refund is undone (kept, marked); a closed period refuses. Not committed."""
    row = conn.execute("SELECT %s FROM money_refund WHERE id = ?" % ", ".join(FIELDS), (row_id,)).fetchone()
    if row is None or row[9]:
        raise CashError("Этой отметки нет или она уже отменена.")
    r = dict(zip(FIELDS, row))
    finance.check_open(conn, r["day"])
    conn.execute("UPDATE money_refund SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, r["id"]))
    _prepay_back(conn, r, now, author)
    text = "Отменено «Вернули клиенту»: заказ №%d — %s, %s" % (r["order_id"], _money(r["amount"]), _ru_day(r["day"]))
    _event(conn, now, author, "money", r["id"], "refund_undo", text)
    if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (r["order_id"],)).fetchone():
        from . import orders
        orders.add_event(conn, r["order_id"], now, author, "edit", text)
    return r


def of_order(conn, order_id: int) -> List[dict]:
    """For the order's card: its refunds (live)."""
    return [r for r in refunds(conn) if int(r["order_id"]) == int(order_id)]


def ledger_rows(conn, start: str, end: str, main_login: str = "owner") -> List[dict]:
    """The refunds as rows of ДДС (finance_ledger.entries): «приход» below 0 — out of the wallet the transfer lies in (given back by the
    receiver) or of «Общая касса» (from Касса; the holder's own card — his wallet)."""
    from . import finance_ledger as fl, finance_recipients, money_cash
    rows = refunds(conn, start, end)
    if not rows:
        return []
    ctx = money_cash._context(conn, main_login)
    rc, login_owner = ctx["rc"], ctx["login_owner"]
    found = money_cash.roles(conn, main_login)
    from . import finance_dds
    sources = finance_dds._sources(conn)
    first: Dict[tuple, str] = {}
    for oid, receiver, day in conn.execute("SELECT order_id, receiver, MIN(day) FROM finance_card_receipt WHERE deleted_at = '' AND order_id IS NOT NULL "
                                           "GROUP BY order_id, receiver"):
        k = (sources.get(int(oid), int(oid)), receiver)
        first[k] = min(first.get(k, day), day)
    out = []
    for r in rows:
        took_day = first.get((sources.get(int(r["order_id"]), int(r["order_id"])), r["receiver"]), r["day"])
        auto = None if finance_recipients.closed_before_auto(conn, took_day) else rc["auto"]
        wallet = finance_recipients.wallet_for(r["receiver"], login_owner, rc["kept"], rc["resolved"], auto) or fl.NONE
        if r["from_kassa"] and money_cash._receiver_role(found, r["receiver"])["kind"] != "kassa":
            wallet = fl.COMMON                                   # a debtor's money given back by Касса: out of «Общая касса»
        out.append({"src": "refund", "id": r["id"], "day": r["day"], "kind": "income", "amount": -round(float(r["amount"]), 2),
                    "article": ARTICLE, "account": "", "from": fl.OUTSIDE, "to": wallet, "order_id": r["order_id"], "comment": r["comment"],
                    "file_id": None, "author": r["author"], "in_dds": True, "note": "«Вернули клиенту»" + (" из кассы" if r["from_kassa"] else ""),
                    "receiver": r["receiver"], "from_kassa": bool(r["from_kassa"])})
    return out


# ---- «Предоплата» of the card (the owner 2026-12-16): a prepayment given back is no longer the order's prepayment -------------------------

PREPAY_WAYS = ("card", "")              # a transfer on a card (ours or typed in «Финансах»); the cash at the point / the B2B balance are no card money


def _group(conn, order_id: int) -> List[int]:
    """The order (as stored in money_refund: the one the transfers count with) first, then the orders merged into it."""
    from . import finance_dds
    sources = finance_dds._sources(conn)
    return [int(order_id)] + sorted(o for o, t in sources.items() if t == int(order_id) and o != int(order_id))


def refunded_of(conn, order_id: int, receiver: Optional[str] = None) -> float:
    """What was given back (live) of the transfers of this order's group (the order it counts with and the orders merged into it)."""
    from . import finance_dds
    sources = finance_dds._sources(conn)
    target = sources.get(int(order_id), int(order_id))
    ids = [o for o, t in sources.items() if t == target] + [target]
    sql = "SELECT COALESCE(SUM(amount), 0) FROM money_refund WHERE deleted_at = '' AND order_id IN (%s)" % ",".join("?" * len(ids))
    args: list = list(ids)
    if receiver is not None:
        sql += " AND receiver = ?"
        args.append(receiver)
    return round(float(conn.execute(sql, args).fetchone()[0]), 2)


def _prepay_take(conn, order_id: int, value: float, now: str, author: str) -> Dict[str, dict]:
    """The refund of `value`: «Сумма предоплаты» of the cards of the group (a prepayment by a card or not said) lessens by it; at 0 the tick
    «Предоплата» is taken off (the receipt of «Получено на карту» stays, no longer bound to the prepayment: given back is not deleted). So a
    cancelled order back in work never makes ДДС take the prepayment again. Returns what each card was ({id: {...}}) for «Отменить»."""
    from . import order_prepay, orders
    left, out = round(float(value), 2), {}
    for cid in _group(conn, order_id):
        if left < CENT:
            break
        row = conn.execute("SELECT prepay, prepay_amount FROM order_card WHERE id = ?", (cid,)).fetchone()
        if row is None or not row[0] or float(row[1] or 0) < CENT:
            continue
        way = order_prepay.get(conn, cid)
        if way["way"] not in PREPAY_WAYS:
            continue
        amount = round(float(row[1]), 2)
        take = round(min(amount, left), 2)
        rest = round(amount - take, 2)
        left = round(left - take, 2)
        mark = finance._mark(conn, cid)                  # the sum the transfers wrote (finance.sync_order): it follows the money left
        out[str(cid)] = {"prepay": 1, "amount": amount, "way": way["way"], "receiver": way["receiver"], "receipt_id": way["receipt_id"],
                         "full": int(way["full"]), "now": rest, "mark": mark}
        if mark is not None and abs(float(mark.get("amount") or 0) - amount) < CENT:
            finance._set_mark(conn, cid, dict(mark, amount=rest) if rest >= CENT else None)
        if rest < CENT:
            conn.execute("UPDATE order_card SET prepay = 0, prepay_amount = 0, updated_at = ? WHERE id = ?", (now, cid))
            conn.execute("UPDATE order_prepay SET way = '', receiver = '', receipt_id = NULL, full = 0, updated_at = ?, updated_by = ? "
                         "WHERE order_id = ?", (now, author, cid))
            text = "Предоплата снята: %s вернули клиенту" % _money(amount)
        else:
            conn.execute("UPDATE order_card SET prepay_amount = ?, updated_at = ? WHERE id = ?", (rest, now, cid))
            conn.execute("UPDATE order_prepay SET full = 0, updated_at = ?, updated_by = ? WHERE order_id = ?", (now, author, cid))
            text = "Сумма предоплаты: %s → %s (%s вернули клиенту), частичная оплата" % (_money(amount), _money(rest), _money(take))
        orders.add_event(conn, cid, now, author, "field", text)
    return out


def _prepay_back(conn, r: dict, now: str, author: str) -> None:
    """«Отменить» of a refund: the cards it changed get «Предоплата» back as it was — unless a person changed it since (then left, said in
    the order's journal)."""
    from . import orders
    try:
        was = json.loads(r.get("prepay_was") or "{}")
    except ValueError:
        return
    for cid, old in sorted(was.items()):
        cid = int(cid)
        row = conn.execute("SELECT prepay, prepay_amount FROM order_card WHERE id = ?", (cid,)).fetchone()
        if row is None:
            continue
        now_on = old["now"] >= CENT
        if bool(row[0]) != now_on or (now_on and abs(float(row[1] or 0) - old["now"]) >= CENT):
            orders.add_event(conn, cid, now, author, "field", "Предоплату не вернули как была (%s): её уже изменили в карточке" % _money(old["amount"]))
            continue
        receipt = old.get("receipt_id")
        if receipt and not conn.execute("SELECT 1 FROM finance_card_receipt WHERE id = ? AND deleted_at = ''", (receipt,)).fetchone():
            receipt = None
        conn.execute("UPDATE order_card SET prepay = 1, prepay_amount = ?, updated_at = ? WHERE id = ?", (old["amount"], now, cid))
        if "mark" in old:
            finance._set_mark(conn, cid, old["mark"])
        conn.execute("INSERT INTO order_prepay (order_id, updated_at, updated_by) VALUES (?,?,?) ON CONFLICT(order_id) DO NOTHING", (cid, now, author))
        conn.execute("UPDATE order_prepay SET way = ?, receiver = ?, receipt_id = ?, full = ?, updated_at = ?, updated_by = ? WHERE order_id = ?",
                     (old["way"] if receipt or old["way"] != "card" else "", old["receiver"] if receipt else "", receipt, old["full"], now, author, cid))
        orders.add_event(conn, cid, now, author, "field", "Предоплата возвращена как была: %s (отменили «Вернули клиенту»)" % _money(old["amount"]))
