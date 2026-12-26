"""«Наличные за выдачу» of a B2B partner that works as «Пункт B2B-партнёра» (the owner 2026-12-10, answer 2).

The buyer of our order pays the partner in cash at the hand-out. It is counted as at our points («наличные у точек»): the sale is written
at once (order_autosale), ДДС puts the cash of the order into the cash wallet of the points (finance_dds, the row «Наличные на точке» /
«Продажа с ОТХ» of the order, its point is the partner's) — the money is ours, it lies at the partner. Nothing new is written to ДДС for
the sale.

What the partner owes in cash = the cash of its point's sold orders (those rows of ДДС, a prepayment left in cash there with them) + the transfers the clients made to the partner's
card («Получено на карту» whose receiver is the partner — «point:<id>» or its login — lying, as ДДС counts it, in the same cash wallet of the
points; the owner 2026-12-14: «как наличные») − what it handed over («Получено») − the reward it kept («Сняли с кассы»: point_cash, the
partner's fee taken from the till; it is a payment to the point, as for our points).

«Получено» is the points' own «Сдача наличных с точки»: a transfer of ДДС from the cash wallet of the points into the wallet chosen
(finance_ledger.add_op) — the cash moves, nothing is counted twice; the row of b2b_cash binds it to the partner. «Отменить» deletes that
operation (a closed period refuses, finance.check_open). The administrator marks; the journal: b2b_cash_received / b2b_cash_undone."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import b2b_methods, form_once, users

ARTICLE = "Сдача наличных с точки"
CENT = 0.005
COMMENT_MAX = 300


class CashError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?, ?, ?, ?)", (now, author, action, json.dumps(detail, ensure_ascii=False)))


def _partners(conn) -> Dict[int, str]:
    """Point → the login of its partner."""
    return {int(r[0]): r[1] for r in conn.execute("SELECT point_id, login FROM b2b_point")}


def _cash_of_points(conn, point_ids) -> Dict[int, List[dict]]:
    """Point → the cash rows of ДДС of its sold orders ({order_id, day, amount}), as finance_dds counts them now."""
    from . import finance_dds
    if not point_ids:
        return {}
    cfg = finance_dds.settings(conn)
    # the cash of the sale and a prepayment the buyer left in cash at the partner («Наличные — оставил на точке»; the review 2026-12-15:
    # it lies at the partner as well)
    rows = [r for r in finance_dds.wanted(conn, cfg)["rows"].values() if r["wallet_to"] == cfg["cash_wallet"] and (
        (r["key"].endswith(":" + finance_dds.CASH) and r["article"] in (finance_dds.ART_CASH, finance_dds.ART_OTH))
        or (r["key"].endswith(":" + finance_dds.PREPAY) and r["comment"] == finance_dds.PREPAY_CASH_NOTE))]
    where = {int(o): p for o, p in conn.execute("SELECT id, point_id FROM order_card WHERE point_id IN (%s)" % ",".join("?" * len(point_ids)),
                                                list(point_ids))}
    out: Dict[int, List[dict]] = {}
    for r in rows:
        pid = where.get(int(r["order_id"] or 0))
        if pid is not None:
            out.setdefault(pid, []).append({"order_id": int(r["order_id"]), "day": r["day"], "amount": round(float(r["amount"]), 2)})
    return out


def _card_of_points(conn, partners: Dict[int, str]) -> Dict[int, List[dict]]:
    """Point → the rows of «Получено на карту» whose receiver is its partner (the key «point:<id>», its login, or one merged into them),
    from the day ДДС counts on, placed by ДДС into the cash wallet of the points ({receipt_id, order_id, day, amount}). A receiver bound by
    hand to another wallet is not here: «Получено» moves the cash of the points only."""
    from . import finance_dds, finance_ledger as fl, finance_recipients
    if not partners:
        return {}
    cfg = finance_dds.settings(conn)
    whose: Dict[str, int] = {}
    for pid, login in partners.items():
        whose[finance_recipients.POINT + str(pid)] = pid
        whose[login] = pid
    resolved = finance_recipients.context(conn)["resolved"]
    out: Dict[int, List[dict]] = {}
    for e in fl.entries(conn, cfg["auto_from"], "2100-12-31"):
        if e["src"] != "receipt" or e["to"] != cfg["cash_wallet"]:
            continue
        key = e.get("receiver") or ""
        pid = whose.get(key, whose.get(resolved.get(key, key)))
        if pid is not None:
            out.setdefault(pid, []).append({"receipt_id": int(e["id"]), "order_id": e["order_id"], "day": e["day"],
                                            "amount": round(float(e["amount"]), 2)})
    return out


def _kept(conn, point_id: int) -> float:
    """«Сняли с кассы» of the point still in force (not cancelled)."""
    return round(float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM point_cash WHERE point_id = ? AND COALESCE(cancelled_at, '') = ''",
                                    (point_id,)).fetchone()[0] or 0), 2)


def received(conn, login: str) -> List[dict]:
    """The «Получено» of the partner, the newest first; the sum and the day are those of its transfer of ДДС now (changed in «Финансы» —
    as changed; deleted there — counted as undone)."""
    rows = conn.execute("SELECT b.id, COALESCE(o.day, b.day), COALESCE(o.amount, b.amount), b.wallet, b.op_id, b.comment, b.at, b.author, "
                        "CASE WHEN b.undone_at != '' THEN b.undone_at WHEN b.via_driver != '' THEN '' "
                        "WHEN o.id IS NULL OR o.deleted_at != '' THEN COALESCE(o.deleted_at, '-') "
                        "ELSE '' END, b.undone_by, b.via_driver FROM b2b_cash b LEFT JOIN finance_op o ON o.id = b.op_id WHERE b.login = ? "
                        "ORDER BY b.id DESC", (users.normalize(login),))
    return [dict(zip(("id", "day", "amount", "wallet", "op_id", "comment", "at", "author", "undone_at", "undone_by", "via_driver"), r))
            for r in rows]


def due(conn, login: str = "") -> List[dict]:
    """The partners' cash («Наличные за выдачу»): [{login, name, point_id, cash, card, received, kept, due, orders, cards}] — of one
    partner or of all that have something; `card`: the clients' transfers to the partner's card (counted as cash); `due` > 0: the
    partner owes it."""
    partners = _partners(conn)
    if login:
        partners = {p: l for p, l in partners.items() if l == users.normalize(login)}
    if not partners:
        return []
    cash = _cash_of_points(conn, list(partners))
    cards = _card_of_points(conn, partners)
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    out = []
    for pid, who in sorted(partners.items(), key=lambda x: x[1]):
        got = round(sum(r["amount"] for r in received(conn, who) if not r["undone_at"]), 2)
        total = round(sum(r["amount"] for r in cash.get(pid, [])), 2)
        card = round(sum(r["amount"] for r in cards.get(pid, [])), 2)
        kept = _kept(conn, pid)
        left = round(total + card - got - kept, 2)
        if login or total or card or got or kept:
            out.append({"login": who, "name": names.get(who, who), "point_id": pid, "cash": total, "card": card, "received": got, "kept": kept,
                        "due": left, "orders": sorted(cash.get(pid, []), key=lambda r: (r["day"], r["order_id"])),
                        "cards": sorted(cards.get(pid, []), key=lambda r: (r["day"], r["receipt_id"]))})
    return out


def receive(conn, login: str, amount, wallet, day: str, comment, now: str, author: str, once: str = "") -> dict:
    """«Получено»: the partner handed over its cash — a transfer of ДДС from the points' cash into `wallet` («Общая касса» by default,
    b2b_cash.wallets), dated `day`; never more than it owes now."""
    login = users.normalize(login)
    pid = b2b_methods.point_of(conn, login)
    if pid is None:
        raise CashError("У клиента нет точки «Пункт B2B-партнёра».")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                       # the debt counted and the transfer written under one lock: never more than the debt
    try:
        form_once.take(conn, once, now)                   # a double press of a part of the debt: the key of the form
        return _receive(conn, login, amount, wallet, day, comment, now, author)
    except BaseException:
        conn.rollback()
        raise


def _receive(conn, login: str, amount, wallet, day: str, comment, now: str, author: str) -> dict:
    from . import finance_dds, finance_ledger as fl
    found = due(conn, login)
    left = found[0]["due"] if found else 0.0
    raw = str(amount or "").strip().replace(" ", "").replace(",", ".")
    try:
        value = round(float(raw), 2) if raw else left
    except ValueError:
        raise CashError("Сумма: нужно число.", "amount") from None
    if value <= CENT:
        raise CashError("Партнёр сейчас ничего не должен." if not raw else "Сумма: больше нуля.", "amount")
    if value > left + CENT:
        raise CashError("Больше долга партнёра: %s ₽." % ("%.2f" % left).replace(".00", ""), "amount")
    key = str(wallet or "").strip()
    if key not in {w["key"] for w in wallets(conn)}:
        raise CashError("Кошелёк: выберите, куда пришли наличные.", "wallet")
    note = " ".join(str(comment or "").split())[:COMMENT_MAX]
    name = users.get_role(conn, login)["display_name"] or login
    cfg = finance_dds.settings(conn)
    try:
        op_id = fl.add_op(conn, {"kind": "transfer", "day": day, "amount": value, "article": ARTICLE, "from": cfg["cash_wallet"], "to": key,
                                 "comment": ("Наличные за выдачу: %s" % name) + ((" · " + note) if note else "")}, now, author)
    except fl.FinanceError as err:
        raise CashError(str(err), "wallet") from None
    cur = conn.execute("INSERT INTO b2b_cash (login, day, amount, wallet, op_id, comment, at, author) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (login, day, value, key, op_id, note, now, author))
    _audit(conn, now, author, "b2b_cash_received", {"login": login, "amount": value, "day": day, "wallet": key})
    conn.commit()
    return {"id": int(cur.lastrowid), "amount": value}


def undo(conn, login: str, cash_id, now: str, author: str) -> float:
    """«Отменить» a «Получено»: its transfer of ДДС is deleted (a closed period refuses), the row stays marked."""
    from . import finance_ledger as fl
    login = users.normalize(login)
    row = next((r for r in received(conn, login) if str(r["id"]) == str(cash_id)), None)
    if row is None or conn.execute("SELECT undone_at FROM b2b_cash WHERE id = ?", (row["id"],)).fetchone()[0]:
        raise CashError("Этой отметки нет или она уже отменена.")
    if row["via_driver"]:                                 # taken by a driver (2026-12-18): no transfer of its own; his debt must hold it
        from . import delivery, finance
        try:
            finance.check_open(conn, row["day"])
        except finance.FinanceError as err:
            raise CashError(str(err)) from None
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")                 # no «Сдал в кассу» of the driver between the check and the update
        if delivery.group_owed(conn, row["via_driver"]) < float(row["amount"]) - CENT:
            conn.rollback()
            raise CashError("Эти деньги водитель уже сдал в кассу (или потратил): сначала отмените его «Сдал в кассу».")
    elif not row["undone_at"]:                            # its transfer still in ДДС: deleted (a closed period refuses)
        try:
            fl.delete_op(conn, row["op_id"], now, author)
        except fl.FinanceError as err:
            conn.rollback()
            raise CashError(str(err)) from None
    conn.execute("UPDATE b2b_cash SET undone_at = ?, undone_by = ? WHERE id = ?", (now, author, row["id"]))
    _audit(conn, now, author, "b2b_cash_undone", {"login": login, "amount": row["amount"], "day": row["day"]})
    conn.commit()
    return row["amount"]


def take_by_driver(conn, login: str, amount, driver: str, day: str, comment, now: str, author: str) -> dict:
    """«Забрал деньги у партнёра» of a driver (the owner 2026-12-18): the partner's cash debt is less by the sum, the driver owes it to
    Касса until «Сдал в кассу» (money_cash.debtors). No transfer of ДДС of its own (op_id 0): delivery.ledger_rows moves it from the cash
    of the points into the driver's money. Never more than the partner owes, never in a closed period. Committed."""
    from . import finance
    login = users.normalize(login)
    if b2b_methods.point_of(conn, login) is None:
        raise CashError("У клиента нет точки «Пункт B2B-партнёра».")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        finance.check_open(conn, day)
        found = due(conn, login)
        left = found[0]["due"] if found else 0.0
        raw = str(amount or "").strip().replace(" ", "").replace(",", ".")
        try:
            value = round(float(raw), 2)
        except ValueError:
            raise CashError("Сумма: нужно число.", "amount") from None
        if value <= CENT:
            raise CashError("Сумма: больше нуля.", "amount")
        if value > left + CENT:
            raise CashError("Больше долга партнёра: %s ₽." % ("%.2f" % max(left, 0)).replace(".00", ""), "amount")
        note = " ".join(str(comment or "").split())[:COMMENT_MAX]
        cur = conn.execute("INSERT INTO b2b_cash (login, day, amount, wallet, op_id, comment, at, author, via_driver) VALUES (?,?,?,?,0,?,?,?,?)",
                           (login, day, value, "driver", note, now, author, users.normalize(driver)))
        _audit(conn, now, author, "b2b_cash_driver", {"login": login, "amount": value, "day": day, "driver": users.normalize(driver)})
        conn.commit()
    except finance.FinanceError as err:
        conn.rollback()
        raise CashError(str(err)) from None
    except BaseException:
        conn.rollback()
        raise
    return {"id": int(cur.lastrowid), "amount": value}


def wallets(conn) -> List[dict]:
    """Where the handed cash goes: any wallet of ours in ДДС, «Общая касса» first (the default, the owner 2026-12-10); never the cash of
    the points it comes from, the supplier, the money given for the expenses, «Не указан»."""
    from . import finance_dds, finance_ledger as fl
    src = finance_dds.settings(conn)["cash_wallet"]
    found = [w for w in fl.wallets(conn) if w["key"] not in (src, fl.POINTS, fl.SUPPLIER, fl.NONE) and not w["key"].startswith(fl.GIVEN)]
    return sorted(found, key=lambda w: w["key"] != fl.COMMON)


def owed_of(conn, login: str) -> Optional[dict]:
    found = due(conn, login)
    return found[0] if found else None
