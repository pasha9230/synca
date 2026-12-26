"""«Финансы → ДДС»: what the panel counts by itself (the owner 2026-12-01, plan «ДДС»). The owner and the partner only.

The money of the clients. An order sold («Выполнено», «Отправлен в ТК»: its sales of «Продажи») brought its sum; of it the transfers on a card
of «Получено на карту» tied to the order are already in the journal (on their own days). The rest is counted here, on the day of the sale:
- «Предоплата» of the card not covered by those transfers: into the wallet of the settings (by default «Не указан»: who got it is not known);
- the rest of an order sent by a carrier («Отправлен в ТК» / «В другой город»): into the wallet of the settings (by default «Не указан»);
- the rest of any other order: the client paid the point in cash → «Наличные у точек» (a setting). «Продажа с ОТХ» when its tyres came from
  «На ОТХ». The cash handed over by a point is a transfer typed by hand («Сдача наличных с точки»).
The supplier. The purchase of an order sold (the sales' purchase as the analytics counts it, at WebMIM's price where there is one) is a debt:
a row «Закупка у поставщика» from the wallet «Поставщик» outward; the payments to the supplier are transfers typed by hand into it. Its balance
above 0 is a deposit, below 0 a debt. The supplier is not money of the business: it is out of «Деньги» (finance_ledger.dds).

Only the sales from the day of the settings («Считать с», by default 27.11.2026 since 2026-12-15, 01.12.2026 before: all is counted anew from then, nothing of before is
changed; a prepayment of an order made before then is taken as in the balances typed for that day). The transfers and the prepayment of
the orders merged into the sold one count with it. The rows live in finance_auto: recounted on every look (refresh) while their day lies in
an open period; a row of a closed period is never changed — what changed after is a correction row on the first open day (refresh)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import finance
from .finance import FinanceError, _event, _money, _ru_day, check_day
from .order_receipt import plural

SETTINGS_KEY = "finance_dds_settings"
AUTO_FROM = "2026-11-27"            # «Считать с» (the owner 2026-12-15: up to 26.11 all is closed and shared)
DEFAULTS = {"auto_from": AUTO_FROM, "cash_wallet": "points", "tk_wallet": "none", "prepay_wallet": "none", "supplier_auto": True,
            "cash_days": 7}
CASH, PREPAY, BUY = "cash", "prepay", "buy"
ART_CASH, ART_OTH, ART_TK, ART_PREPAY = "Наличные на точке", "Продажа с ОТХ", "Отправка ТК", "Предоплата"
ART_BUY = "Закупка у поставщика"
CENT = 0.005
PREPAY_CASH_NOTE = "предоплата наличными на точке"       # the comment of a prepayment left in cash at the point (b2b_cash reads it)
FIELDS = ("key", "day", "kind", "amount", "article", "wallet_from", "wallet_to", "order_id", "comment")


class DdsError(FinanceError):
    """A refused action; the text is for the person."""


# ---- the settings -------------------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULTS)
    out.update({k: v for k, v in data.items() if k in DEFAULTS})
    out["supplier_auto"] = bool(out["supplier_auto"])
    try:
        out["cash_days"] = max(1, min(90, int(out["cash_days"])))
    except (TypeError, ValueError):
        out["cash_days"] = DEFAULTS["cash_days"]
    return out


def _wallet(conn, value, none_ok: bool) -> str:
    from . import finance_ledger as fl
    key = str(value or "").strip()
    if none_ok and key == fl.NONE:
        return key
    key = fl.check_wallet(conn, key)
    if key == fl.SUPPLIER:
        raise DdsError("Деньги клиентов не попадают в кошелёк «Поставщик»: выберите кошелёк участника или «Наличные у точек».")
    return key


def save_settings(conn, form: dict, now: str, author: str) -> bool:
    """«Как считать деньги клиентов и поставщика»: the day the counting starts, the wallets, the purchase on/off, the days of the cash."""
    from . import finance_ledger as fl
    old = settings(conn)
    try:
        days = int(str(form.get("cash_days", "")).strip() or old["cash_days"])
    except ValueError:
        raise DdsError("«Наличные у точки дольше»: целое число дней.") from None
    if not 1 <= days <= 90:
        raise DdsError("«Наличные у точки дольше»: от 1 до 90 дней.")
    new = {"auto_from": check_day(form.get("auto_from") or old["auto_from"]),
           "cash_wallet": _wallet(conn, form.get("cash_wallet") or old["cash_wallet"], False),
           "tk_wallet": _wallet(conn, form.get("tk_wallet") or old["tk_wallet"], True),
           "prepay_wallet": _wallet(conn, form.get("prepay_wallet") or old["prepay_wallet"], True),
           "supplier_auto": str(form.get("supplier_auto", "")) in ("1", "on", "true"), "cash_days": days}
    if new == old:
        return False
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (SETTINGS_KEY, json.dumps(new)))
    label = lambda k: fl.wallet_label(conn, k)                                   # noqa: E731
    _event(conn, now, author, "ledger", 0, "dds_settings", "ДДС: считать с %s; остаток заказа — «%s», ТК — «%s», предоплата без перевода — "
           "«%s»; закупка у поставщика — %s; наличные у точки дольше %d дн. — в «Проверить»" % (
               _ru_day(new["auto_from"]), label(new["cash_wallet"]), label(new["tk_wallet"]), label(new["prepay_wallet"]),
               "считается" if new["supplier_auto"] else "не считается", new["cash_days"]))
    return True


# ---- what the panel counts: the rows it wants ---------------------------------------------------------------------------------------------

def _orders(conn, cfg: dict) -> Dict[int, dict]:
    """Order → {day, revenue, cost, point, oth} of its live sales from `auto_from` on (the day and the point of its first sale)."""
    from . import oth_sale, order_report, sales as sales_store
    rows = [r for r in sales_store.list_sales(conn, cfg["auto_from"], "") if r["source"] == "order"]
    from_oth = oth_sale.sale_ids(conn)
    counted = sorted(order_report._counted(conn, rows, repeats=False), key=lambda x: (x["day"], x["id"]))
    # an order sold from «На ОТХ» whole («Продать» of the order or of its record of storage, by the point or the office; «Новый клиент» of
    # all its tyres): they came from ОТХ, as a take does — the same orders order_report.oth_pieces pays the points for (the audit
    # 2026-12-16: such a sale was counted as an ordinary one, the debt for ОТХ missed it). Marked by the journal: a sale written again
    # after a reversal of such an order still counts as from ОТХ (rare).
    from . import point_arrival
    from .oth_swap import swaps
    ids = {order_report._order_id(r["note"]) for r in counted} - {None, 0}
    sold_oth = point_arrival.sold_from_oth(conn, ids) | (set(swaps(conn)) & ids)
    out: Dict[int, dict] = {}
    for r in counted:
        order_id = order_report._order_id(r["note"])
        if not order_id:
            continue
        got = out.setdefault(order_id, {"day": r["day"], "revenue": 0.0, "cost": 0.0, "point": r.get("point") or "", "oth": order_id in sold_oth})
        got["revenue"] += float(r["sale_total"])
        got["cost"] += float(r["cost_total"])
        got["oth"] = got["oth"] or r["id"] in from_oth
    return out


def _sources(conn) -> Dict[int, int]:
    """An order merged into another (an active merge, its tyres moved) → the order it lives in now (through a chain of merges)."""
    step = {r[0]: r[1] for r in conn.execute("SELECT s.order_id, m.into_order FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id "
                                             "WHERE s.ref = 0 AND m.undone_at = ''")}
    out = {}
    for order_id in step:
        target, seen = order_id, set()
        while target in step and target not in seen:
            seen.add(target)
            target = step[target]
        out[order_id] = target
    return out


def _receipts(conn, order_ids, sources: Optional[Dict[int, int]] = None) -> Dict[int, float]:
    """The transfers on a card tied to each order, those of the orders merged into it counted with it (a merge moves no transfer), less
    what was given back to the client («Вернули клиенту», money_refund)."""
    sources = _sources(conn) if sources is None else sources
    out: Dict[int, float] = {}
    for order_id, amount in conn.execute("SELECT order_id, amount FROM finance_card_receipt WHERE deleted_at = '' AND order_id IS NOT NULL"):
        target = sources.get(order_id, order_id)
        if target in order_ids:
            out[target] = out.get(target, 0.0) + float(amount)
    from . import money_refund                     # «Вернули клиенту» (2026-12-16): the money given back is no longer the client's payment
    for order_id, amount in money_refund.by_order(conn).items():
        target = sources.get(order_id, order_id)
        if target in out:
            out[target] = round(out[target] - amount, 2)
    return out


def _cards(conn, order_ids, sources: Dict[int, int]) -> Dict[int, dict]:
    """{prepay: the prepayment of the order and of the orders merged into it, early: one of them was made before the counting began,
    tk: sent by a carrier}."""
    from . import order_intercity
    tk = order_intercity.enabled_ids(conn)
    cfg_from = settings(conn)["auto_from"]
    from . import order_prepay                         # «Как получена предоплата» of the card (2026-12-12)
    from_balance, in_cash = order_prepay.balance_ids(conn), order_prepay.cash_ids(conn)
    from . import order_partial                        # a prepayment moved to the rest of a partial issue (2026-12-14) is the first order's
    first = order_partial.origins(conn)
    out: Dict[int, dict] = {i: {"prepay": 0.0, "early": False, "tk": False, "cash": False} for i in order_ids}
    rows = conn.execute("SELECT c.id, c.prepay, c.prepay_amount, s.code, c.created_at FROM order_card c "
                        "LEFT JOIN order_stage s ON s.id = c.stage_id").fetchall()
    made = {r[0]: r[4] for r in rows} if first else {}
    for cid, prepay, amount, code, created in rows:
        if cid in first:
            created = min(str(created or ""), str(made.get(first[cid]) or created or ""))
        target = sources.get(cid, cid)
        if target not in out:
            continue
        if cid in from_balance:                         # a payment from the B2B balance: in b2b_money, never money of its own here
            continue
        if prepay and float(amount or 0) > 0:
            out[target]["prepay"] += float(amount)
            out[target]["cash"] = out[target]["cash"] or cid in in_cash
            out[target]["early"] = out[target]["early"] or str(created or "")[:10] < cfg_from
        if cid == target:
            out[target]["tk"] = cid in tk or code == "shipped"
    return out


def wanted(conn, cfg: Optional[dict] = None) -> dict:
    """{"rows": {key: row}, "overpaid": [{order_id, revenue, receipts}], "early": [{order_id, prepay}]}: the rows the sales ask for now.
    A prepayment of an order made before the counting began is in the balances typed for that day: it lowers the cash, no row of its own."""
    from . import finance_ledger as fl
    cfg = cfg or settings(conn)
    orders = _orders(conn, cfg)
    ids = set(orders)
    sources = _sources(conn)
    got = _receipts(conn, ids, sources)
    cards = _cards(conn, ids, sources)
    rows: Dict[str, dict] = {}
    overpaid, early = [], []
    from . import b2b_money                                     # a B2B order: its money comes by its payments (b2b_money), never its sale
    b2b = b2b_money.counted_orders(conn)

    def put(order_id: int, part: str, **row):
        key = "o:%d:%s" % (order_id, part)
        rows[key] = dict({"key": key, "order_id": order_id, "wallet_from": fl.OUTSIDE, "wallet_to": fl.OUTSIDE, "kind": "income"}, **row)
    for order_id, o in sorted(orders.items()):
        card = cards[order_id]
        if order_id in b2b:                                     # its transfers are in the journal; its card's prepayment — as before
            revenue, receipts = round(o["revenue"], 2), round(got.get(order_id, 0.0), 2)
            prepay = round(max(0.0, min(card["prepay"], revenue) - receipts), 2)
            if prepay >= CENT and card["early"]:
                early.append({"order_id": order_id, "prepay": prepay})
            elif prepay >= CENT:
                put(order_id, PREPAY, day=o["day"], amount=prepay, article=ART_PREPAY,
                    wallet_to=cfg["cash_wallet"] if card["cash"] else cfg["prepay_wallet"],
                    comment=PREPAY_CASH_NOTE if card["cash"] else "предоплата по карточке B2B-заказа без записи «Получено на карту»")
            if cfg["supplier_auto"] and o["cost"] >= CENT:
                put(order_id, BUY, day=o["day"], amount=round(o["cost"], 2), article=ART_BUY, kind="expense", wallet_from=fl.SUPPLIER,
                    comment="закупка проданных шин (долг поставщику)")
            continue
        revenue, receipts = round(o["revenue"], 2), round(got.get(order_id, 0.0), 2)
        prepay = round(max(0.0, min(card["prepay"], revenue) - receipts), 2)
        rest = round(revenue - receipts - prepay, 2)
        where = (" · точка «%s»" % o["point"]) if o["point"] else ""
        if prepay >= CENT and card["early"]:
            early.append({"order_id": order_id, "prepay": prepay})
        elif prepay >= CENT:
            put(order_id, PREPAY, day=o["day"], amount=prepay, article=ART_PREPAY,
                wallet_to=cfg["cash_wallet"] if card["cash"] else cfg["prepay_wallet"],
                comment=PREPAY_CASH_NOTE if card["cash"] else "предоплата по карточке заказа без записи «Получено на карту»")
        if rest >= CENT:
            if card["tk"]:
                put(order_id, CASH, day=o["day"], amount=rest, article=ART_TK, wallet_to=cfg["tk_wallet"],
                    comment="отправка ТК: сумма заказа %s − переводы на карту %s" % (_money(revenue), _money(receipts)))
            else:
                put(order_id, CASH, day=o["day"], amount=rest, article=ART_OTH if o["oth"] else ART_CASH, wallet_to=cfg["cash_wallet"],
                    comment="сумма заказа %s − переводы на карту %s%s%s" % (_money(revenue), _money(receipts),
                                                                             (" − предоплата %s" % _money(prepay)) if prepay >= CENT else "", where))
        elif rest <= -CENT:
            overpaid.append({"order_id": order_id, "revenue": revenue, "receipts": receipts})
        if cfg["supplier_auto"] and o["cost"] >= CENT:
            put(order_id, BUY, day=o["day"], amount=round(o["cost"], 2), article=ART_BUY, kind="expense", wallet_from=fl.SUPPLIER,
                comment="закупка проданных шин (долг поставщику)")
    rows.update(b2b_money.dds_rows(conn, cfg["auto_from"]))
    return {"rows": rows, "overpaid": overpaid, "early": early}


def _same(a: dict, b: dict) -> bool:
    return all((round(a[k], 2) == round(b[k], 2)) if k == "amount" else a[k] == b[k] for k in FIELDS)


def stored(conn, start: str = "2000-01-01", end: str = "2100-01-01") -> List[dict]:
    return [dict(zip(FIELDS, r)) for r in conn.execute("SELECT %s FROM finance_auto WHERE day BETWEEN ? AND ? ORDER BY day, key"
                                                       % ", ".join(FIELDS), (start, end))]


def _base(key: str) -> str:
    return ":".join(key.split(":")[:3])


def refresh(conn, now: str = "") -> dict:
    """The rows of finance_auto made as the sales ask. A row of a closed period is never changed: what the sales ask beyond it (a second
    sale, a reversal, a sale written into a closed period) is a correction row «o:N:part:<day>» on the first open day — the correction of the
    next period, made by itself. A change of the settings or of a name touches the open rows only. Not committed: the caller does.
    {"changed": rows written, "fixes": [{key, order_id, day, article, amount}] — the corrections, "overpaid", "early"}."""
    want = wanted(conn)
    have: Dict[str, List[dict]] = {}
    for r in stored(conn):
        have.setdefault(_base(r["key"]), []).append(r)
    closed: Dict[str, Optional[dict]] = {}

    def shut(day: str) -> Optional[dict]:
        if day not in closed:
            closed[day] = finance.closed_period(conn, day)
        return closed[day]

    def first_open(day: str) -> str:
        for _ in range(1000):
            found = shut(day)
            if not found:
                return day
            day = (date.fromisoformat(found["end"]) + timedelta(days=1)).isoformat()
        return day
    changed, fixes = 0, []
    for base in sorted(set(want["rows"]) | set(have)):
        new, rows = want["rows"].get(base), have.get(base, [])
        frozen = [r for r in rows if shut(r["day"])]
        target = None
        if not frozen and new and not shut(new["day"]):
            target = new
        else:
            rest = round((new["amount"] if new else 0.0) - sum(r["amount"] for r in frozen), 2)
            if abs(rest) >= CENT:
                like = new or frozen[0]
                day = first_open(like["day"])
                key = base if not any(r["key"] == base for r in frozen) else "%s:%s" % (base, day)
                target = dict(like, key=key, day=day, amount=rest, comment="поправка: период %s закрыт, изменилось после закрытия (%s)" % (
                    _ru_day(like["day"]), like["article"]))
                fixes.append({"key": key, "order_id": like["order_id"], "day": day, "article": like["article"], "amount": rest})
        for r in rows:
            if r in frozen or (target and r["key"] == target["key"]):
                continue
            conn.execute("DELETE FROM finance_auto WHERE key = ?", (r["key"],))
            changed += 1
        if target is None:
            continue
        old = next((r for r in rows if r["key"] == target["key"]), None)
        if old and _same(old, target):
            continue
        conn.execute("INSERT INTO finance_auto (%s, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET day = excluded.day, "
                     "kind = excluded.kind, amount = excluded.amount, article = excluded.article, wallet_from = excluded.wallet_from, "
                     "wallet_to = excluded.wallet_to, order_id = excluded.order_id, comment = excluded.comment, updated_at = excluded.updated_at"
                     % ", ".join(FIELDS), tuple(target[k] for k in FIELDS) + (now,))
        changed += 1
    return {"changed": changed, "fixes": fixes, "overpaid": want["overpaid"], "early": want["early"]}


# ---- «Ожидается» and «Проверить» ----------------------------------------------------------------------------------------------------------

def expected(conn, today: str, money_end: float, supplier_end: float) -> dict:
    """What the panel already knows is coming: the clients of the orders «На точке» (their sum − the transfers and the prepayment),
    what the points are owed now («Выплаты точкам»), the supplier's balance."""
    rows = conn.execute("SELECT c.id, c.prepay, c.prepay_amount FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                        "WHERE s.code = 'at_point'").fetchall()
    ids = {r[0] for r in rows}
    sums: Dict[int, float] = {}
    for order_id, qty, unit in conn.execute("SELECT order_id, qty, sale_unit FROM order_item"):
        if order_id in ids:
            sums[order_id] = sums.get(order_id, 0.0) + int(qty) * float(unit)
    got = _receipts(conn, ids)
    clients = 0.0
    for cid, prepay, amount in rows:
        paid = max(got.get(cid, 0.0), float(amount or 0) if prepay else 0.0)
        clients += max(0.0, sums.get(cid, 0.0) - paid)
    points: Optional[float] = None
    try:
        from . import point_payouts
        report = point_payouts.ledger_report(conn, today, today, today)
        points = round(sum(point_payouts.balance(conn, pid, today, report)["total"] for (pid,) in conn.execute("SELECT id FROM point")), 2)
    except Exception:                                                     # the money shown stays; this one line says «не посчитано»
        points = None
    after = round(money_end + clients - (points or 0.0) + supplier_end, 2)
    return {"clients": round(clients, 2), "orders": len(rows), "points": points, "supplier": round(supplier_end, 2), "after": after}


def checks(conn, result: dict, today: str) -> List[dict]:
    """«Проверить»: [{level ("err" | "warn"), text, link}] for the office."""
    from . import finance_ledger as fl
    cfg = settings(conn)
    start, end = result["start"], result["end"]
    out = []
    since = max(start, cfg["auto_from"])
    if since <= end:
        empty = [r[0] for r in conn.execute(
            "SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.kind = 'won' AND c.sale_ids IN ('[]', '') "
            "AND substr(c.entered_at, 1, 10) BETWEEN ? AND ? ORDER BY c.id", (since, end))]
        if empty:
            out.append({"level": "err", "text": "«Выполнено» без записанной продажи — %d %s: %s. Деньги клиента и закупка не посчитаны."
                        % (len(empty), plural(len(empty), ("заказ", "заказа", "заказов")), ", ".join("№%d" % i for i in empty[:10]) + (" …" if len(empty) > 10 else "")),
                        "link": "/orders/%d" % empty[0]})
    loose = conn.execute("SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE deleted_at = '' AND order_id IS NULL "
                         "AND day BETWEEN ? AND ?", (start, end)).fetchone()
    if loose[0]:
        out.append({"level": "warn", "text": "Перевод на карту без заказа — %d %s на %s: если это оплата заказа, укажите номер, "
                    "иначе по заказу посчитаются ещё и наличные." % (loose[0], plural(loose[0], ("запись", "записи", "записей")), _money(loose[1])), "link": "/finance/card?from=%s&to=%s" % (start, end)})
    unknown = [r for r in stored(conn, start, end) if r["wallet_to"] == fl.NONE]
    if unknown:
        out.append({"level": "warn", "text": "Не известно, у кого деньги: %d %s на %s (%s). Внесите «Получено на карту» по заказу "
                    "или выберите кошелёк в «Кошельки»." % (len(unknown), plural(len(unknown), ("запись", "записи", "записей")), _money(sum(r["amount"] for r in unknown)),
                                                                     ", ".join(sorted({r["article"] for r in unknown}))),
                    "link": "/finance/ledger?from=%s&to=%s&w=none" % (start, end)})
    for o in result.get("auto", {}).get("overpaid", []):
        out.append({"level": "warn", "text": "Заказ №%d: переводов на карту %s больше суммы продажи %s." % (
            o["order_id"], _money(o["receipts"]), _money(o["revenue"])), "link": "/orders/%d" % o["order_id"]})
    fixes = [f for f in result.get("auto", {}).get("fixes", []) if start <= f["day"] <= end]
    if fixes:
        out.append({"level": "warn", "text": "Поправки после закрытия периода — %d: %s. Закрытый период не меняется: разница записана в первый "
                    "открытый день." % (len(fixes), "; ".join("заказ №%s, «%s» %s на %s" % (f["order_id"], f["article"], _money(f["amount"]) if
                                                                                        f["amount"] >= 0 else "−" + _money(-f["amount"]), _ru_day(f["day"]))
                                                         for f in fixes[:5]) + (" …" if len(fixes) > 5 else "")),
                    "link": "/finance/ledger?from=%s&to=%s" % (start, end)})
    early = result.get("auto", {}).get("early", [])
    if early:
        out.append({"level": "warn", "text": "Предоплата заказов, оформленных до %s, — %d %s на %s: считается полученной раньше и вошедшей "
                    "во введённые остатки (отдельной строки нет). Если её получили позже — внесите «Получено на карту» по заказу." % (
                        _ru_day(cfg["auto_from"]), len(early), plural(len(early), ("заказ", "заказа", "заказов")), _money(sum(e["prepay"] for e in early))), "link": "/finance/card"})
    cash = next((w for w in result["wallets"] if w["key"] == cfg["cash_wallet"]), None)
    if cash and cash["end"] >= 1:
        last = conn.execute("SELECT MAX(day) FROM finance_op WHERE deleted_at = '' AND kind = 'transfer' AND wallet_from = ? AND day <= ?",
                            (cfg["cash_wallet"], end)).fetchone()[0]
        first = conn.execute("SELECT MIN(day) FROM finance_auto WHERE wallet_to = ? AND day <= ?", (cfg["cash_wallet"], end)).fetchone()[0]
        mark = last or first
        if mark:
            days = (date.fromisoformat(min(today, end)) - date.fromisoformat(mark)).days
            if days >= cfg["cash_days"]:
                out.append({"level": "warn", "text": "«%s»: %s, последняя сдача %s — %d дн. назад (порог %d дн.)." % (
                    cash["name"], _money(cash["end"]), _ru_day(last) if last else "не вносилась", days, cfg["cash_days"]),
                    "link": "/finance/ledger?from=%s&to=%s&w=%s" % (start, end, cfg["cash_wallet"])})
    none = next((w for w in result["wallets"] if w["key"] == fl.NONE), None)
    if none and abs(none["end"]) >= 1 and not unknown:
        out.append({"level": "warn", "text": "В кошельке «Не указан» %s: записи без кошелька." % _money(none["end"]),
                    "link": "/finance/ledger?from=%s&to=%s&w=none" % (start, end)})
    m = result.get("match") or {}
    if not m.get("error") and abs(m.get("rest", 0)) >= 1:
        out.append({"level": "err", "text": "Сверка с прибылью: не объяснено %s." % _money(m["rest"]), "link": "#dds-match"})
    return out


# ---- the period shown by default ---------------------------------------------------------------------------------------------------------

def default_period(today: str) -> tuple:
    """This month to today; on the 1st — the whole last month (the page is never empty on the 1st)."""
    d = date.fromisoformat(today)
    if d.day == 1:
        last = d - timedelta(days=1)
        return last.replace(day=1).isoformat(), last.isoformat()
    return d.replace(day=1).isoformat(), today
