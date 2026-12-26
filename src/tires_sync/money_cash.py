"""«Финансы → Деньги»: one Касса and who owes it (the owner 2026-12-15, plans/2026-12-15-dds-simple-model.md, memory/decisions.md 15.12).

The model, in the owner's words:
- «Касса» is the money at the holder of the assets (the participant «держатель активов» of «Раздел прибыли»): the cash the clients pay at our points (in
  Касса at once — nobody marks a hand-over), the transfers on the holder's own card («на карте»), «Общая касса». In the wallets of ДДС
  (finance_ledger) it is «Общая касса» + the cash wallet of the points (ДДС settings, «Наличные у точек» by default) + the holder's own
  money («m:<id>»). Nothing of ДДС is moved to count it: the rows are read and sorted (`lines`).
- A transfer on the card of anybody else — a point, a partner, an operator, a new person — is a debt of that person to Касса until he
  hands it over in cash: «Сдал в кассу» (table money_handover, only the administrator by default — the function «cash_handover» of «Роли и
  права»). A point's transfers lie in the cash wallet of the points in ДДС (#284): in Касса's wallets but owed, so they are left out of
  Касса until handed over; a person's lie in his own wallet («m:<id>») or «Не указан»: his hand-over is a transfer of ДДС into «Общая
  касса» (finance_ledger.entries, src «handover»).
- A B2B partner «Пункт B2B-партнёра» owes the cash of its hand-outs (b2b_cash, «Получено» there): the same left out of Касса until received.
- «На руках» of «Деление прибыли» (finance_split.compute) = taken on the card − handed over; the holder's card is Касса, never on his hands.
- The counting starts on «Считать с» of ДДС (finance_dds AUTO_FROM, 27.11.2026 inclusive: up to 26.11 all is closed and shared; the
  sales of 27–30.11 are Касса as any); the payouts to the points from `points_from` (01.12.2026: settled before — a payout dated before
  is not Касса's). The balance of Касса on the start is `start_balance` (0 by default; the
  administrator types it, the journal keeps it).
- The supplier (MIM): the debt for the tyres sold from «ОТХ» is apart (paid by «Оплата поставщику за ОТХ»); the prepayment (deposit) is
  counted only when `supplier_prepay` is on (off by default, the owner 2026-12-15: «пока не считаем»).
- «Расчётный счёт» (`bank`): a wallet for the payments by invoice / QR / on the site — off by default, a place kept for the future.

A row of a closed period (finance.check_open) is never added nor cancelled. Nothing written before is rewritten."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Dict, List, Optional

from . import finance, form_once
from .finance import FinanceError, _event, _money, _ru_day, check_amount, check_comment, check_day

SETTINGS_KEY = "money_cash_settings"
POINTS_FROM = "2026-12-01"
DEFAULTS = {"points_from": POINTS_FROM, "start_balance": 0.0, "bank": False, "supplier_prepay": False}
HANDOVER_ARTICLE = "Сдал в кассу"
OTH_PAY_ARTICLE = "Оплата поставщику за ОТХ"
BANK, BANK_NAME = "bank", "Расчётный счёт"
CENT = 0.005
MAX_BALANCE = 100_000_000

# the lines of Касса (the order of the screen)
IN_CASH, IN_CARD, IN_HANDED, IN_B2B, IN_OTHER = "cash", "card", "handed", "b2b", "other_in"
OUT_SUPPLIER, OUT_EXPENSE, OUT_POINTS, OUT_OTHER, OUT_REFUND = "supplier", "expense", "points", "other_out", "refund"
LINES = ((IN_CASH, "Наличные на наших точках", 1), (IN_CARD, "Переводы на карту держателю кассы", 1),
         (IN_HANDED, "Сдали в кассу (точки, люди, пункты B2B-партнёров)", 1), (IN_B2B, "B2B-клиенты оплатили", 1),
         (IN_OTHER, "Другой приход (отправка ТК, предоплата, прочее)", 1),
         (OUT_SUPPLIER, "Оплата поставщику MIM", -1), (OUT_EXPENSE, "Расходы из кассы", -1),
         (OUT_POINTS, "Выплаты точкам (взяли из кассы)", -1), (OUT_REFUND, "Вернули клиентам (из кассы)", -1),
         (OUT_OTHER, "Другой уход (выдано участникам, прочее)", -1))


class CashError(FinanceError):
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
    out["bank"], out["supplier_prepay"] = bool(out["bank"]), bool(out["supplier_prepay"])
    try:
        out["start_balance"] = round(float(out["start_balance"]), 2)
    except (TypeError, ValueError):
        out["start_balance"] = 0.0
    from . import finance_dds
    out["start"] = finance_dds.settings(conn)["auto_from"]         # «Считать с»: one day for ДДС and Касса
    return out


def save_settings(conn, form: dict, now: str, author: str) -> bool:
    """The administrator: the balance of Касса on the start, the day the points are counted from, «Расчётный счёт» and the prepayment
    to the supplier on/off. The journal names each change."""
    from .amounts import parse_amount
    old = settings(conn)
    raw = str(form.get("start_balance", "")).strip()
    try:
        balance = round(parse_amount(raw), 2) if raw else old["start_balance"]
    except ValueError:
        raise CashError("Остаток кассы на старт: нужно число.") from None
    if abs(balance) > MAX_BALANCE:
        raise CashError("Остаток кассы на старт: не больше 100 000 000 ₽.")
    points_from = check_day(form.get("points_from") or old["points_from"])
    new = {"points_from": points_from, "start_balance": balance,
           "bank": str(form.get("bank", "")) in ("1", "on", "true"),
           "supplier_prepay": str(form.get("supplier_prepay", "")) in ("1", "on", "true")}
    was = {k: old[k] for k in DEFAULTS}
    if new == was:
        return False
    texts = []
    if new["start_balance"] != was["start_balance"]:
        texts.append("остаток кассы на %s: %s → %s" % (_ru_day(old["start"]), _signed(was["start_balance"]), _signed(new["start_balance"])))
    if new["points_from"] != was["points_from"]:
        texts.append("точки считаются с %s (было с %s)" % (_ru_day(new["points_from"]), _ru_day(was["points_from"])))
    if new["bank"] != was["bank"]:
        texts.append("«%s» %s" % (BANK_NAME, "включён" if new["bank"] else "выключен"))
    if new["supplier_prepay"] != was["supplier_prepay"]:
        texts.append("предоплата поставщику %s" % ("считается" if new["supplier_prepay"] else "не считается"))
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (SETTINGS_KEY, json.dumps(new)))
    _event(conn, now, author, "money", 0, "settings", "Деньги: " + "; ".join(texts))
    return True


def _signed(value: float) -> str:
    return ("−" + _money(-value)) if value < 0 else _money(value)


def bank_on(conn) -> bool:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        return bool(json.loads(row[0]).get("bank")) if row else False
    except (ValueError, AttributeError):
        return False


# ---- who is who: Касса, the debtors -------------------------------------------------------------------------------------------------------

def holders(conn) -> List[dict]:
    """The participants «держатель активов»: their own money is Касса."""
    from . import finance_split
    return [m for m in finance_split.settings(conn)["members"] if m["role"] == "holder"]


def kassa_wallets(conn) -> set:
    """The wallets of ДДС that are Касса: «Общая касса», the cash of the points (and the cash wallet of the settings), the holders' own."""
    from . import finance_dds, finance_ledger as fl
    keys = {fl.COMMON, fl.POINTS, finance_dds.settings(conn)["cash_wallet"]} - {fl.NONE, fl.SUPPLIER}
    return keys | {fl.OWN + str(m["id"]) for m in holders(conn)}


def _context(conn, main_login: str) -> dict:
    from . import finance_recipients, finance_split
    login_owner: Dict[str, int] = {}
    for m in finance_split.settings(conn)["members"]:
        for login in m["logins"]:
            login_owner.setdefault(login, m["id"])
    items = finance_recipients.listing(conn, main_login)
    rc = finance_recipients.context(conn, main_login)
    return {"items": {i["key"]: i for i in items}, "login_owner": login_owner, "rc": rc}


def roles(conn, main_login: str = "owner") -> Dict[str, dict]:
    """Every receiver of «Получатели денег» (its group: a merged one counts as its target) → {"key" (the group), "label", "kind": "kassa"
    (its card is Касса: the holder, a card bound to «Общая касса») / "b2b" (a B2B partner: b2b_cash) / "point" / "person" (owes Касса),
    "wallet" (where ДДС puts its money now, "" — «Не указан»), "member" (a participant id or None)}."""
    from . import finance_ledger as fl, finance_recipients
    ctx = _context(conn, main_login)
    items, rc, login_owner = ctx["items"], ctx["rc"], ctx["login_owner"]
    kassa = kassa_wallets(conn)
    holder_ids = {m["id"] for m in holders(conn)}
    out = {}
    for key, i in items.items():
        group = i["merged_into"] or key
        head = items.get(group, i)
        wallet = finance_recipients.wallet_for(key, login_owner, rc["kept"], rc["resolved"], rc["auto"]) or ""
        member = fl.member_of(wallet) if wallet.startswith(fl.OWN) else None
        if head["kind"] == "b2b":
            kind = "b2b"
        elif head["kind"] == "point" and not (wallet == fl.COMMON and finance_recipients.wallet_for(
                key, login_owner, rc["kept"], rc["resolved"]) == fl.COMMON):
            kind = "point"                                     # a point owes Касса what it took on its card (a binding by hand to «Общая касса»: Касса)
        elif (member is not None and member in holder_ids) or (wallet in kassa and member is None):
            kind = "kassa"
        else:
            kind = "person"
        out[key] = {"key": group, "label": head["label"], "kind": kind, "wallet": wallet, "member": member, "point_kind": head["kind"] == "point"}
    return out


def _receiver_role(found: Dict[str, dict], key: str) -> dict:
    """A receiver the list no longer has (a login removed): a person who owes."""
    return found.get(key) or {"key": key, "label": key, "kind": "person", "wallet": "", "member": None, "point_kind": False}


# ---- «Сдал в кассу» -----------------------------------------------------------------------------------------------------------------------

HANDOVER_FIELDS = ("id", "day", "receiver", "amount", "comment", "author", "created_at", "deleted_at", "deleted_by", "via_driver")


def handovers(conn, start: str = "2000-01-01", end: str = "2100-01-01", with_deleted: bool = False) -> List[dict]:
    rows = conn.execute("SELECT %s FROM money_handover WHERE day BETWEEN ? AND ?%s ORDER BY day, id" % (
        ", ".join(HANDOVER_FIELDS), "" if with_deleted else " AND deleted_at = ''"), (start, end))
    return [dict(zip(HANDOVER_FIELDS, r)) for r in rows]


def _first_day(conn, role: dict, cfg: dict) -> str:
    """A point and a person owe from the start of the counting alike (the owner 2026-12-15: «точки с 01.12» is about the payouts only)."""
    return cfg["start"]


def _received(conn, keys: set, since: str, end: str) -> List[dict]:
    if not keys:
        return []
    marks = ",".join("?" * len(keys))
    rows = conn.execute("SELECT id, day, receiver, amount, order_id, comment FROM finance_card_receipt WHERE deleted_at = '' AND day BETWEEN ? AND ? "
                        "AND receiver IN (%s) ORDER BY day, id" % marks, (since, end) + tuple(sorted(keys)))
    return [dict(zip(("id", "day", "receiver", "amount", "order_id", "comment"), r)) for r in rows]


def card_expenses(conn, member_ids, since: str, end: str) -> List[dict]:
    """The expenses a participant (not the holder of the assets) paid from his own wallet («m:<id>»: the money he took on his card) —
    the owner 2026-12-16: they lessen his debt to Касса. From `since` (the start of the counting) to `end`; an imported row, a row of a
    closed period (closed_covers counts it), a row «Выплата точкам» the points' accrual replaces (finance_split.period_expenses) are left
    out — the same rows finance_split.compute takes."""
    from . import finance_ledger as fl, finance_split, point_payouts
    ids = sorted({int(m) for m in member_ids if m is not None})
    if not ids:
        return []
    wallets = [fl.OWN + str(m) for m in ids]
    rows = conn.execute("SELECT id, day, article, amount, comment, wallet FROM finance_expense WHERE deleted_at = '' AND batch_id IS NULL "
                        "AND day BETWEEN ? AND ? AND wallet IN (%s) ORDER BY day, id" % ",".join("?" * len(wallets)),
                        (since, end) + tuple(wallets))
    out = []
    for r in rows:
        e = dict(zip(("id", "day", "article", "amount", "comment", "wallet"), r))
        if finance.closed_period(conn, e["day"]):
            continue
        if e["article"] == finance_split.POINTS_ARTICLE and e["day"] >= point_payouts.LEDGER_FROM:
            continue
        e["member"] = fl.member_of(e["wallet"])
        out.append(e)
    return out


def closed_covers(conn, member_ids, since: str, end: str) -> List[dict]:
    """What the closed periods of «Деление прибыли» took of the hands for these expenses (its result «card_cover», 2026-12-16): one row
    a period and participant, on the period's last day. A period closed before the rule has none — its expenses went to «вернуть
    расходы» there. The rows lie inside the period: debtors pays the period off as a whole (its «на руках»), they only show why."""
    ids = {int(m) for m in member_ids if m is not None}
    out = []
    if not ids:
        return out
    for pid, first, last, raw in conn.execute("SELECT id, start_day, end_day, result_json FROM finance_period WHERE end_day BETWEEN ? AND ? "
                                              "ORDER BY end_day, id", (since, end)):
        try:
            cover = (json.loads(raw) or {}).get("card_cover") or {}
        except (ValueError, AttributeError):
            cover = {}
        for member, amount in sorted(cover.items()):
            if str(member).isdigit() and int(member) in ids and abs(float(amount)) >= CENT:
                out.append({"id": pid, "day": last, "member": int(member), "amount": round(float(amount), 2),
                            "article": "зачтены в делении прибыли %s–%s" % (_ru_day(first), _ru_day(last)), "comment": ""})
    return out


def closed_refunds(conn, since: str = "2000-01-01", end: str = "2100-01-01") -> List[dict]:
    """What the closed periods of «Деление прибыли» gave back to the drivers (their own money spent on the runs, the owner 2026-12-20):
    [{id (the period), day (its last; closed ahead of its end — the day of the closing), first, last, key (the group of debtors), name,
    amount, days ([[the day of an expense, its part given back]])}] — its result «driver_refund»; a period closed before the rule has none.
    A period no longer closed gives the debt back by itself."""
    out = []
    for pid, first, last, closed_at, raw in conn.execute("SELECT id, start_day, end_day, closed_at, result_json FROM finance_period "
                                                         "WHERE result_json LIKE '%driver_refund%' ORDER BY end_day, id"):
        day = min(last, str(closed_at or last)[:10])
        if not since <= day <= end:
            continue
        try:
            rows = (json.loads(raw) or {}).get("driver_refund") or []
        except (ValueError, AttributeError):
            rows = []
        for r in rows:
            if abs(float(r.get("amount") or 0)) >= CENT:
                out.append({"id": pid, "day": day, "first": first, "last": last, "key": str(r["key"]), "name": str(r.get("name") or r["key"]),
                            "amount": round(float(r["amount"]), 2), "days": r.get("days") or []})
    return out


def _repaid_of(rows: List[dict], group: dict, start: str) -> List[dict]:
    """The refunds of a group of debtors for the expenses counted since `start`: an expense before the beginning of the counting is not in
    his debt any more, and neither is its refund (Касса paid it all the same)."""
    out = []
    for r in rows:
        if r["key"] == group["key"] or r["key"] in group["keys"]:
            amount = round(sum(float(a) for d, a in r["days"] if d >= start), 2) if r["days"] else r["amount"]
            if amount >= CENT:
                out.append(dict(r, amount=amount))
    return out


def drivers_refund(conn, end: str, main_login: str = "owner") -> List[dict]:
    """«Возместить водителю»: what Касса owes the drivers on `end` («Касса должна водителю»: the expenses of the runs from their own
    money above what they hold), never more than it owes now and never more than those very expenses not given back yet (a minus of
    another kind — a deleted receipt, a wallet bound to a participant — is no refund): [{key, name, amount, days}]. Closing the period
    pays it (closed_refunds). The expense itself is in the expenses of the period already: nobody's share changes."""
    from . import delivery
    cfg = settings(conn)
    logins = sorted({o["driver"] for o in delivery.driver_ops(conn, cfg["start"], end)}) if end >= cfg["start"] else []
    if not logins:
        return []
    found = roles(conn, main_login)
    keys = {found[x]["key"] if x in found else x for x in logins}
    then = {d["key"]: d for d in debtors(conn, end, main_login) if d["key"] in keys and d["kind"] == "person"}
    today = {d["key"]: d["owed"] for d in debtors(conn, main_login=main_login) if d["key"] in keys}
    own = [dict(e, key=found[e["driver"]]["key"] if e["driver"] in found else e["driver"])
           for e in delivery.expenses(conn, start=cfg["start"], end=end) if e["source"] == "own"]
    repaid = closed_refunds(conn)
    out = []
    for key, d in sorted(then.items()):
        group = {"key": key, "keys": {x for x in logins if (found[x]["key"] if x in found else x) == key}}
        by_day: Dict[str, float] = {}
        for e in own:
            if e["key"] == key:
                by_day[e["day"]] = round(by_day.get(e["day"], 0.0) + float(e["amount"]), 2)
        for r in _repaid_of(repaid, group, cfg["start"]):                          # given back already: each of its own day
            for day, part in r["days"]:
                if day in by_day:
                    by_day[day] = round(by_day[day] - float(part), 2)
        left = [[day, part] for day, part in sorted(by_day.items(), reverse=True) if part >= CENT]     # the latest first: what he
        # collected covered the earlier ones
        amount = round(min(-d["owed"], -today.get(key, 0.0), sum(p for _, p in left)), 2)
        if amount < CENT:
            continue
        days, rest = [], amount
        for day, part in left:
            take = round(min(part, rest), 2)
            if take >= CENT:
                days.append([day, take])
                rest = round(rest - take, 2)
        out.append({"key": key, "name": d["label"], "amount": amount, "days": days})
    return out


def debtors(conn, end: str = "2100-01-01", main_login: str = "owner", start: str = "") -> List[dict]:
    """Who owes Касса what he took on his card (the points and the people; B2B partners — b2b_cash): [{key, label, kind ("point" /
    "person"), received, handed, spent (the expenses paid from his card money: card_expenses), refunded (given back to the
    clients by himself: money_refund), owed (on `end`; below 0 — Касса owes him:
    «вернуть расходы»), before (owed on the day before `start`), ops: [{day, what, order_id, amount (+ took, − handed, − spent), id,
    src}] of `start`..`end`}], the biggest debt first; everybody who had anything. A participant's expenses go to one of his rows (the
    one that took the most on the card).
    The owner 2026-12-16: a closed period of «Деление прибыли» pays a participant's debt off — what he took on the card, handed over and
    spent inside it is counted there («на руках», «вернуть расходы»), so the ops of its days leave the debt: one row «Погашено делением
    прибыли за …» on its last day (`cleared`: what all the closed periods paid off). Any closed period alike (before this rule too: its
    days are counted there as well); a period no longer closed gives the debt back by itself. Only a receiver whose wallet is a
    participant's (not the holder's): a person, a point bound by hand to his wallet (finance_split counts its card on his hands). A point
    on its own wallet, a person who is no participant (his card is on nobody's hands there), the holder — never paid off so."""
    cfg = settings(conn)
    found = roles(conn, main_login)
    holder_ids = {m["id"] for m in holders(conn)}
    groups: Dict[str, dict] = {}
    for key, role in found.items():
        if role["kind"] in ("point", "person"):
            g = groups.setdefault(role["key"], {"key": role["key"], "label": role["label"], "kind": role["kind"], "keys": set(), "first": None,
                                                "members": set()})
            g["keys"].add(key)
            g["first"] = _first_day(conn, role, cfg)
            if role["kind"] == "person" and role["member"] is not None and role["member"] not in holder_ids:
                g["members"].add(role["member"])
            if role["member"] is not None and role["member"] not in holder_ids:
                g["split"] = True                                # its card is on a participant's hands in «Деление прибыли» (a point bound by hand too)
    known = set(found)
    for (key,) in conn.execute("SELECT DISTINCT receiver FROM money_handover WHERE deleted_at = ''"):
        if key not in known:                                     # a hand-over of a receiver the list lost: still his
            groups.setdefault(key, {"key": key, "label": key, "kind": "person", "keys": {key}, "first": cfg["start"], "members": set()})
    from . import delivery                                      # a driver (the owner 2026-12-18): what he took from the points and partners, his expenses
    drv = delivery.driver_ops(conn, cfg["start"], end)
    for login in sorted({o["driver"] for o in drv}):
        if login not in found and login not in groups:
            groups[login] = {"key": login, "label": login, "kind": "person", "keys": {login}, "first": cfg["start"], "members": set()}
    repaid_rows = closed_refunds(conn, end=end)
    took_of = {k: _received(conn, g["keys"], g["first"], end) for k, g in groups.items()}
    from . import money_refund                                   # «Вернули клиенту» by himself (2026-12-16): his debt lessens
    given_back = [r for r in money_refund.refunds(conn, cfg["start"], end) if not r["from_kassa"]]
    held = money_refund.cash_debts(conn, main_login, end)        # the client's cash a point keeps for an order not in work (2026-12-16)
    cash_parts = point_cash_parts(conn, main_login, end, held, found) if held else {}
    spent_of: Dict[str, List[dict]] = {}
    members = {m for g in groups.values() for m in g["members"]}
    for e in card_expenses(conn, members, cfg["start"], end) + closed_covers(conn, members, cfg["start"], end):
        mine = [k for k, g in groups.items() if e["member"] in g["members"]]
        if mine:                                                 # one row per participant: the one that took the most on the card
            best = max(sorted(mine), key=lambda k: sum(float(r["amount"]) for r in took_of[k]))
            spent_of.setdefault(best, []).append(e)
    closed = [{"id": r[0], "start": r[1], "end": r[2]} for r in conn.execute(
        "SELECT id, start_day, end_day FROM finance_period WHERE end_day >= ? AND start_day <= ? ORDER BY start_day, id", (cfg["start"], end))]
    out = []
    for gk, g in groups.items():
        took = took_of[gk]
        gave = [h for h in handovers(conn, cfg["start"], end) if h["receiver"] in g["keys"] or h["receiver"] == g["key"]]
        used = spent_of.get(gk, [])
        back = [r for r in given_back if r["receiver"] in g["keys"] or r["receiver"] == g["key"]]
        kept = [c for c in held if c["receiver"] in g["keys"] or c["receiver"] == g["key"]]
        received = round(sum(float(r["amount"]) for r in took) + sum(c["amount"] for c in kept), 2)
        handed = round(sum(float(h["amount"]) for h in gave), 2)
        spent = round(sum(float(e["amount"]) for e in used), 2)
        refunded = round(sum(float(r["amount"]) for r in back), 2)
        mine_drv = [o for o in drv if o["driver"] in g["keys"] or o["driver"] == g["key"]]
        collected = round(sum(o["amount"] for o in mine_drv if o["amount"] > 0), 2)
        drv_spent = round(-sum(o["amount"] for o in mine_drv if o["amount"] < 0), 2)
        received = round(received + collected, 2)
        spent = round(spent + drv_spent, 2)
        mine_repaid = _repaid_of(repaid_rows, g, cfg["start"])
        repaid = round(sum(r["amount"] for r in mine_repaid), 2)
        if not took and not gave and not used and not back and not kept and not mine_drv and not mine_repaid:
            continue
        ops = [{"day": r["day"], "what": "Перевод на карту" + ((" · " + r["comment"]) if r["comment"] else ""), "order_id": r["order_id"],
                "amount": round(float(r["amount"]), 2), "id": r["id"], "src": "receipt"} for r in took]
        ops += [{"day": o["day"], "what": o["what"], "order_id": None, "amount": o["amount"], "id": o["id"], "src": o["src"]} for o in mine_drv]
        ops += [{"day": h["day"], "what": (("Забрал водитель %s" % delivery.driver_name(conn, h["via_driver"])) if h.get("via_driver") else HANDOVER_ARTICLE)
                 + ((" · " + h["comment"]) if h["comment"] else ""), "order_id": None,
                 "amount": -round(float(h["amount"]), 2), "id": h["id"], "src": "handover", "author": h["author"],
                 "cash_part": -cash_parts.get(h["id"], 0.0)} for h in gave]
        ops += [{"day": e["day"], "what": "Расход%s: %s%s" % ("" if "wallet" in e else "ы из денег на карте", e["article"],
                                                         (" · " + e["comment"]) if e["comment"] else ""), "order_id": None,
                 "amount": -round(float(e["amount"]), 2), "id": e["id"], "src": "expense" if "wallet" in e else "split"} for e in used]
        ops += [{"day": c["day"], "what": "Предоплата наличными у точки: заказ №%d (%s) — %s" % (
                     c["order_id"], c["why"], "сдано в кассу, учтено в кассе" if c.get("in_kassa") else
                     "клиенту вернула касса" if c.get("by_kassa", 0) >= c["amount"] - CENT else "вернуть клиенту"),
                 "order_id": c["order_id"], "amount": round(c["amount"], 2), "id": c["order_id"], "src": "cash_prepay", "cash": True} for c in kept]
        ops += [{"day": r["day"], "what": "Вернули клиенту%s: заказ №%d, %s%s" % (" наличные предоплаты" if r["way"] == money_refund.CASH else "",
                                                                             r["order_id"], _money(r["amount"]),
                                                                             (" · " + r["comment"]) if r["comment"] else ""),
                 "order_id": r["order_id"], "amount": -round(float(r["amount"]), 2), "id": r["id"], "src": "refund", "author": r["author"],
                 "cash": r["way"] == money_refund.CASH} for r in back]
        ops += [{"day": r["day"], "what": "Возместили расходы при закрытии периода %s–%s" % (_ru_day(r["first"]), _ru_day(r["last"])),
                 "order_id": None, "amount": r["amount"], "id": r["id"], "src": "driver_refund"} for r in mine_repaid]
        cleared = 0.0
        if g.get("split"):
            for p in closed:                                     # the days of a closed «Деление прибыли»: paid off there
                # the point's cash (the client's prepayment it kept, its hand-over to Касса, its refund) is not split: not paid off there
                inside = sum(o["amount"] - o.get("cash_part", 0.0) for o in ops if p["start"] <= o["day"] <= p["end"] and not o.get("cash"))
                if abs(inside) >= CENT:
                    cleared += inside
                    ops.append({"day": min(p["end"], end), "what": "Погашено делением прибыли за %s–%s: %s" % (
                        _ru_day(p["start"]), _ru_day(p["end"]), _signed(round(inside, 2))), "order_id": None,
                        "amount": -round(inside, 2), "id": p["id"], "src": "split_close"})
        cleared = round(cleared, 2)
        before = round(sum(o["amount"] for o in ops if start and o["day"] < start), 2)
        shown = sorted((o for o in ops if not start or o["day"] >= start),
                       key=lambda o: (o["day"], o["src"] == "split_close", o["src"] not in ("receipt", "cash_prepay"), o["id"]))
        out.append({"key": g["key"], "label": g["label"], "kind": g["kind"], "received": received, "handed": handed, "spent": spent,
                    "refunded": refunded, "cleared": cleared, "repaid": repaid,
                    "owed": round(received - handed - spent - refunded - cleared + repaid, 2), "before": before, "ops": shown,
                    "took_period": round(sum(o["amount"] for o in shown if o["amount"] > 0), 2),
                    "gave_period": round(-sum(o["amount"] for o in shown if o["amount"] < 0), 2)})
    return sorted(out, key=lambda d: (d["kind"] != "point", -d["owed"], d["label"]))


def owed_of(conn, key: str, end: str = "2100-01-01", main_login: str = "owner") -> float:
    found = next((d for d in debtors(conn, end, main_login) if d["key"] == key), None)
    return found["owed"] if found else 0.0


def add_handover(conn, receiver, day, amount, comment, now: str, author: str, today: str, main_login: str = "owner", via_driver: str = "",
                 once: str = "") -> int:
    """«Сдал в кассу»: the person (a point) handed over in cash what he took on his card. Never more than he owes on that day, never a
    day before the counting starts, in the future or in a closed period. Not committed: the caller commits."""
    cfg = settings(conn)
    found = roles(conn, main_login)
    key = str(receiver or "").strip()
    role = found.get(key)
    if role is None or role["kind"] not in ("point", "person"):
        if role is not None and role["kind"] == "b2b":
            raise CashError("B2B-партнёр сдаёт наличные кнопкой «Получено» в его карточке («B2B → Клиенты»).")
        raise CashError("Кто сдал: выберите из списка тех, кто должен кассе.")
    key = role["key"]
    day = check_day(day)
    if day > today[:10]:
        raise CashError("Дата: не позже сегодняшнего дня.")
    if day < cfg["start"]:
        raise CashError("Дата: учёт денег начинается с %s." % _ru_day(cfg["start"]))
    finance.check_open(conn, day)
    value = check_amount(amount)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                       # the debt counted and the row written under one lock: never more than the debt
    try:
        form_once.take(conn, once, now)                   # a double press of a part of the debt: the key of the form
        return _add_handover(conn, role, key, day, value, comment, now, author, main_login, via_driver)
    except BaseException:
        conn.rollback()
        raise


def _add_handover(conn, role, key, day, value, comment, now, author, main_login, via_driver: str = "") -> int:
    # never more than he owes on that day (taken by then − handed by then) nor than he owes now (handed later counted too)
    owed = min(owed_of(conn, key, day, main_login), owed_of(conn, key, "2100-01-01", main_login))
    if value > owed + CENT:
        raise CashError("Больше, чем должен кассе: %s." % _money(max(owed, 0.0)) if owed > CENT else "%s ничего не должен кассе." % role["label"])
    note = check_comment(comment)
    cur = conn.execute("INSERT INTO money_handover (day, receiver, amount, comment, author, created_at, via_driver) VALUES (?,?,?,?,?,?,?)",
                       (day, key, value, note, author, now, via_driver))
    _store_cash_split(conn, int(cur.lastrowid), main_login)
    _event(conn, now, author, "money", cur.lastrowid, "handover", "%s: %s — %s, %s%s" % (
        ("Забрал водитель %s у точки" % via_driver) if via_driver else "Сдал в кассу", role["label"], _money(value), _ru_day(day),
        (" · " + note) if note else ""))
    return int(cur.lastrowid)


def cancel_handover(conn, row_id, now: str, author: str) -> dict:
    """«Отменить»: the hand-over is undone (kept, marked); a closed period refuses. Not committed."""
    row = conn.execute("SELECT %s FROM money_handover WHERE id = ?" % ", ".join(HANDOVER_FIELDS), (row_id,)).fetchone()
    if row is None or row[7]:
        raise CashError("Этой отметки нет или она уже отменена.")
    r = dict(zip(HANDOVER_FIELDS, row))
    finance.check_open(conn, r["day"])
    if r["via_driver"]:
        from . import delivery
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")                 # no «Сдал в кассу» of the driver between the check and the update
    if r["via_driver"] and delivery.group_owed(conn, r["via_driver"]) < float(r["amount"]) - CENT:
        conn.rollback()
        raise CashError("Эти деньги водитель уже сдал в кассу (или потратил): сначала отмените его «Сдал в кассу».")
    conn.execute("UPDATE money_handover SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, r["id"]))
    _event(conn, now, author, "money", r["id"], "handover_undo", "Отменено «Сдал в кассу»: %s — %s, %s" % (
        r["receiver"], _money(r["amount"]), _ru_day(r["day"])))
    return r


def ledger_rows(conn, start: str, end: str, main_login: str = "owner") -> List[dict]:
    """The hand-overs as transfers of ДДС: from where the person's card money lies (his own wallet, «Не указан», the cash of the points
    for a point) into «Общая касса» (finance_ledger.entries)."""
    from . import finance_ledger as fl, finance_recipients
    rows = handovers(conn, start, end)
    repaid = closed_refunds(conn, start, end)
    if not rows and not repaid:
        return []
    ctx = _context(conn, main_login)
    rc, login_owner = ctx["rc"], ctx["login_owner"]
    out = []
    for r in repaid:                                             # the closing of the period gave the driver his own money back: out of Касса
        to = finance_recipients.wallet_for(r["key"], login_owner, rc["kept"], rc["resolved"], rc["auto"]) or fl.NONE
        out.append({"src": "driver_refund", "id": "%d:%s" % (r["id"], r["key"]), "day": r["day"], "kind": "transfer", "amount": r["amount"],
                    "article": "Возмещение водителю", "account": "", "from": fl.COMMON, "to": to, "order_id": None,
                    "comment": "%s: расходы рейсов из своих, период %s–%s закрыт" % (r["name"], _ru_day(r["first"]), _ru_day(r["last"])),
                    "file_id": None, "author": "", "in_dds": True, "note": "закрытие периода"})
    for h in rows:
        auto = None if finance_recipients.closed_before_auto(conn, h["day"]) else rc["auto"]
        wallet = finance_recipients.wallet_for(h["receiver"], login_owner, rc["kept"], rc["resolved"], auto) or fl.NONE
        to = fl.COMMON                                           # taken by a driver (2026-12-18): into his money, not Касса yet
        if h["via_driver"]:
            to = finance_recipients.wallet_for(h["via_driver"], login_owner, rc["kept"], rc["resolved"], auto) or fl.NONE
        out.append({"src": "handover", "id": h["id"], "day": h["day"], "kind": "transfer", "amount": round(float(h["amount"]), 2),
                    "article": HANDOVER_ARTICLE, "account": "", "from": wallet, "to": to, "order_id": None, "via_driver": h["via_driver"],
                    "comment": h["comment"], "file_id": None, "author": h["author"], "in_dds": True,
                    "note": "забрал водитель" if h["via_driver"] else "«Сдал в кассу»",
                    "receiver": h["receiver"]})
    return out


def point_cash_parts(conn, main_login: str = "owner", end: str = "2100-01-01", held: Optional[List[dict]] = None,
                     found: Optional[Dict[str, dict]] = None) -> Dict[int, float]:
    """What of each hand-over («Сдал в кассу») of a point paid the client's cash prepayment it kept (money_refund.cash_debts, 2026-12-16)
    rather than the money taken on its card: hand-over id → sum (2026-12-17, the review of #311). That cash is on nobody's hands in
    «Деление прибыли» — so its hand-over never lessens a participant's «на руках» (a point bound by hand to his wallet) nor is paid off by
    a closed period. One rule, by the days: a hand-over pays first the point's cash still kept on its day (kept − given back by the point
    itself − the hand-overs before it; given back by Касса lessens nothing: the hand-over paid it), the rest is its card money."""
    return {hid: round(sum(per.values()), 2) for hid, per in cash_split(conn, main_login, end, held, found).items()}


def cash_split(conn, main_login: str = "owner", end: str = "2100-01-01", held: Optional[List[dict]] = None,
               found: Optional[Dict[str, dict]] = None) -> Dict[int, Dict[tuple, float]]:
    """point_cash_parts by the orders: hand-over id → {(order, receiver of cash_debts): sum}. The kept cash of a point is paid in the order
    of its days (then the order №); a refund by the point itself lessens the cash of its order (more than it — the next ones)."""
    from . import finance_dds, money_refund
    held = money_refund.cash_debts(conn, main_login, end) if held is None else held
    if not held:
        return {}
    found = roles(conn, main_login) if found is None else found
    group = lambda key: _receiver_role(found, key)["key"]        # noqa: E731
    sources = finance_dds._sources(conn)
    events: Dict[str, list] = {}
    for c in held:
        events.setdefault(group(c["receiver"]), []).append((c["day"], 0, int(c["order_id"]), (int(c["order_id"]), c["receiver"]),
                                                            float(c["amount"])))
    for r in money_refund.refunds(conn, "2000-01-01", end, way=money_refund.CASH):
        if not r["from_kassa"] and group(r["receiver"]) in events:
            oid = sources.get(int(r["order_id"]), int(r["order_id"]))
            events[group(r["receiver"])].append((r["day"], 1, int(r["id"]), (oid, r["receiver"]), -float(r["amount"])))
    for h in handovers(conn, "2000-01-01", end):
        if group(h["receiver"]) in events:
            events[group(h["receiver"])].append((h["day"], 2, int(h["id"]), None, float(h["amount"])))
    out: Dict[int, Dict[tuple, float]] = {}
    for evs in events.values():
        left: Dict[tuple, float] = {}                            # the cash still kept, by the order (in the order it came)
        for _day, kind, row_id, key, amount in sorted(evs, key=lambda e: e[:3]):
            if kind == 0:
                left[key] = left.get(key, 0.0) + amount
                continue
            if kind == 1:                                        # given back by the point: its order first, the rest from the others
                need = -amount
                for k in [key] + [k for k in left if k != key]:
                    take = min(need, max(left.get(k, 0.0), 0.0))
                    if take > 0:
                        left[k] -= take
                        need -= take
                continue
            rest = amount
            for k in left:
                part = round(min(rest, max(left[k], 0.0)), 2)
                if part >= CENT:
                    out.setdefault(row_id, {})[k] = part
                    left[k] -= part
                    rest -= part
    return out


def _store_cash_split(conn, row_id: int, main_login: str) -> None:
    """Writes once what the new hand-over paid of the kept cash of each order (money_handover_cash): back in work or sold later, the order
    keeps that cash in Касса (the owner 2026-12-17: «деньги у точки — предоплата или оплата — это уже касса»)."""
    from . import money_refund
    if not money_refund._any_cash(conn):
        return                                                   # no cash prepayment at all (most bases): nothing to write
    for (oid, receiver), part in cash_split(conn, main_login).get(int(row_id), {}).items():
        conn.execute("INSERT OR REPLACE INTO money_handover_cash (handover_id, order_id, receiver, amount) VALUES (?,?,?,?)",
                     (int(row_id), int(oid), receiver, part))


def handed_by_login(conn, start: str, end: str, skip, main_login: str = "owner") -> Dict[str, float]:
    """For «На руках» of «Деление прибыли»: what each receiver handed over in the period (the days `skip` says are not counted) of the
    money taken on the card — a point's hand-over of the client's cash it kept is not (point_cash_parts)."""
    rows = [h for h in handovers(conn, start, end) if not skip(h["day"])]
    parts = point_cash_parts(conn, main_login) if rows else {}
    out: Dict[str, float] = {}
    for h in rows:
        value = float(h["amount"]) - parts.get(h["id"], 0.0)
        if value >= CENT:
            out[h["receiver"]] = out.get(h["receiver"], 0.0) + value
    return out


# ---- Касса ------------------------------------------------------------------------------------------------------------------------------

def _b2b(conn) -> dict:
    """What of the cash wallet is a B2B partner's (left out of Касса until «Получено»): its points, the operations of its «Получено»."""
    points = {int(r[0]) for r in conn.execute("SELECT point_id FROM b2b_point")}
    ops = {int(r[0]) for r in conn.execute("SELECT op_id FROM b2b_cash WHERE op_id IS NOT NULL")}
    where = {}
    if points:
        where = {int(o): int(p) for o, p in conn.execute("SELECT id, point_id FROM order_card WHERE point_id IN (%s)" % ",".join("?" * len(points)),
                                                         sorted(points))}
    return {"points": points, "ops": ops, "order_point": where}


def classify(conn, rows: List[dict], main_login: str = "owner") -> List[dict]:
    """Each row of ДДС that moves Касса → {"line", "amount" (signed), "row"}; the rest is not Касса's (a row inside it, a debtor's money)."""
    from . import finance_dds, finance_ledger as fl
    cfg = settings(conn)
    kassa = kassa_wallets(conn)
    found = roles(conn, main_login)
    b2b = _b2b(conn)
    kept, sources = None, {}
    out = []
    for r in rows:
        if not r.get("in_dds", True):
            continue
        into, out_of = r["to"] in kassa, r["from"] in kassa
        line = None
        if r["src"] == "receipt":
            role = _receiver_role(found, r.get("receiver") or "")
            owed = role["kind"] in ("b2b", "point")
            if into and not owed:
                line = IN_CARD
        elif r["src"] == "refund":
            # «Вернули клиенту» (2026-12-16): from Касса — Касса lessens; given back by the one who took it — his debt lessens, not Касса
            if r.get("from_kassa") and r.get("cash"):              # the point's cash given back by Касса (2026-12-17): a transfer out of it
                out.append({"line": OUT_REFUND, "amount": -round(float(r["amount"]), 2), "row": r})
            elif r.get("from_kassa") and into:
                out.append({"line": OUT_REFUND, "amount": round(float(r["amount"]), 2), "row": r})     # «приход» below 0: already signed
            continue
        elif r["src"] == "collect" or (r["src"] == "handover" and r.get("via_driver")) or (r["src"] == "expense" and r.get("driver")):
            continue                                               # taken (or spent, a run's expense) by a driver: Касса gets it when he hands it over (2026-12-18)
        elif r["src"] == "handover":
            line = IN_HANDED                                       # a point (inside Касса but owed) or a person (from his wallet)
        elif r["src"] == "auto":
            if r["from"] == fl.SUPPLIER:
                line = None
            elif str(r["id"]).startswith("b:"):                     # a B2B client's advance / payment / money given back (b2b_money)
                line = IN_B2B if into else (OUT_OTHER if out_of else None)
            elif not into:
                line = None
            elif b2b["order_point"].get(int(r["order_id"] or 0)) in b2b["points"]:
                line = None                                        # the cash at a B2B partner: its debt until «Получено»
            elif r["article"] == finance_dds.ART_PREPAY and r["comment"] == finance_dds.PREPAY_CASH_NOTE:
                # the cash prepayment the point already handed over («Сдал в кассу») while the order was not in work: in Касса since
                # then, its sale never counts it again (the owner 2026-12-17)
                if kept is None:
                    from . import money_refund
                    kept, sources = money_refund.kassa_kept(conn), finance_dds._sources(conn)
                oid = sources.get(int(r["order_id"] or 0), int(r["order_id"] or 0))
                part = round(min(float(r["amount"]), kept.get(oid, 0.0)), 2)
                if part >= CENT:
                    kept[oid] = round(kept[oid] - part, 2)
                if float(r["amount"]) - part >= CENT:
                    out.append({"line": IN_CASH, "amount": round(float(r["amount"]) - part, 2), "row": r})
                continue
            elif r["article"] in (finance_dds.ART_CASH, finance_dds.ART_OTH):
                line = IN_CASH
            else:
                line = IN_OTHER
        elif r["src"] == "point":
            if out_of and r.get("point_id") not in b2b["points"] and r["day"] >= cfg["points_from"]:
                line = OUT_POINTS                                  # a partner's reward kept from its cash: its debt, never Касса
        elif r["src"] == "op" and int(r["id"]) in b2b["ops"]:
            line = IN_HANDED if into else None                   # «Получено» of a partner: into Касса only (a wallet of the kassa)
        elif into and not out_of:
            line = IN_OTHER
        elif out_of and not into:
            if r["to"] == fl.SUPPLIER:
                line = OUT_SUPPLIER
            elif r["src"] in ("expense", "driver_refund"):          # the driver's own money given back: his expense, now paid by Касса
                line = OUT_EXPENSE
            else:
                line = OUT_OTHER
        if line is None:
            continue
        sign = dict((k, s) for k, _n, s in LINES)[line]
        out.append({"line": line, "amount": round(sign * float(r["amount"]), 2), "row": r})
    return out


def kassa(conn, start: str, end: str, now: str = "", main_login: str = "owner") -> dict:
    """Касса of the period: {"start_day", "before" (on `start`), "after" (at the end of `end`), "lines": [{key, name, amount}],
    "card": what of it came on the holder's card in the period, "rows" (classified rows of the period)}. The rows the panel counts (finance_dds)
    are made anew first (not committed)."""
    from . import finance_dds, finance_ledger as fl
    cfg = settings(conn)
    finance_dds.refresh(conn, now)
    first = cfg["start"]
    rows = [r for r in fl.entries(conn, first, end) if r["day"] >= first]
    sorted_rows = classify(conn, rows, main_login)
    before = cfg["start_balance"] + sum(x["amount"] for x in sorted_rows if x["row"]["day"] < start)
    period = [x for x in sorted_rows if x["row"]["day"] >= start]
    lines = []
    for key, name, _sign in LINES:
        total = round(sum(x["amount"] for x in period if x["line"] == key), 2)
        lines.append({"key": key, "name": name, "amount": total})
    after = round(before + sum(x["amount"] for x in period), 2)
    holder_wallets = {fl.OWN + str(m["id"]) for m in holders(conn)}
    card = round(sum(x["amount"] for x in period if x["line"] == IN_CARD and x["row"]["to"] in holder_wallets), 2)
    return {"start_day": first, "start_balance": cfg["start_balance"], "before": round(before, 2), "after": after, "lines": lines,
            "card": card, "rows": period}


# ---- the supplier -----------------------------------------------------------------------------------------------------------------------

def supplier(conn, end: str = "2100-01-01") -> dict:
    """The supplier MIM from the start: {"oth": the debt for the tyres sold from ОТХ (their purchase − «Оплата поставщику за ОТХ»),
    "oth_rows": [{order_id, day, cost, point}], "oth_paid", "prepay_on", "prepay": the deposit when counted (paid ahead − the purchase of
    the other sold orders + the returns), "paid", "spent"}."""
    from . import finance_dds, finance_ledger as fl
    cfg = settings(conn)
    sold = finance_dds._orders(conn, dict(finance_dds.settings(conn), auto_from=cfg["start"]))
    oth_rows, spent = [], 0.0
    for order_id, o in sorted(sold.items(), key=lambda kv: (kv[1]["day"], kv[0])):
        if o["day"] > end:
            continue
        if o["oth"]:
            oth_rows.append({"order_id": order_id, "day": o["day"], "cost": round(o["cost"], 2), "point": o["point"]})
        else:
            spent += o["cost"]
    paid = oth_paid = back = 0.0
    for r in fl.entries(conn, cfg["start"], end):
        if r["to"] == fl.SUPPLIER and fl.is_money(r["from"]):
            if r["article"] == OTH_PAY_ARTICLE:
                oth_paid += float(r["amount"])
            else:
                paid += float(r["amount"])
        elif r["from"] == fl.SUPPLIER and fl.is_money(r["to"]):
            back += float(r["amount"])
    oth = round(sum(r["cost"] for r in oth_rows) - oth_paid, 2)
    return {"oth": oth, "oth_rows": oth_rows, "oth_cost": round(sum(r["cost"] for r in oth_rows), 2), "oth_paid": round(oth_paid, 2),
            "prepay_on": cfg["supplier_prepay"], "paid": round(paid, 2), "spent": round(spent, 2), "back": round(back, 2),
            "prepay": round(paid - spent - back, 2) if cfg["supplier_prepay"] else None}


# ---- the days ---------------------------------------------------------------------------------------------------------------------------

def default_period(today: str) -> tuple:
    d = date.fromisoformat(today)
    if d.day == 1:
        last = d - timedelta(days=1)
        return last.replace(day=1).isoformat(), last.isoformat()
    return d.replace(day=1).isoformat(), today


# ---- «Зачислено за точками» (the screen «Финансы → Деньги», 2026-12-15) -------------------------------------------------------------------

STEPS = {"day": "По дням", "week": "По неделям", "month": "По месяцам"}


def _bucket(day: str, step: str) -> tuple:
    """(key, label) of the column a day falls in: the day, its week (Mon–Sun) or its month."""
    from datetime import date, timedelta
    d = date.fromisoformat(day)
    if step == "day":
        return day, d.strftime("%d.%m")
    if step == "month":
        return day[:7], d.strftime("%m.%Y")
    monday = d - timedelta(days=d.weekday())
    sunday = monday + timedelta(days=6)
    return monday.isoformat(), "%s–%s" % (monday.strftime("%d.%m"), sunday.strftime("%d.%m"))


def by_points(conn, start: str, end: str, step: str = "week") -> dict:
    """The sold orders of our points in the period (the sales ДДС counts, by the day and the point of the first sale; B2B partners' points
    left out — their cash is theirs until «Получено»): {"step", "cols": [{key, label}], "rows": [{point, cells {key: sum}, total, count,
    cash, card, other, orders: [{day, order_id, amount, card, cash, other, word}]}], "total": {cells, total, count}}. «На карту» — the
    transfers tied to the order (of anyone); «other» — a B2B client's order, sent by a carrier, a prepayment not on a card (ДДС puts them
    elsewhere); «наличные» — the rest (in Касса). Reads only."""
    from . import finance_dds
    step = step if step in STEPS else "week"
    cfg = finance_dds.settings(conn)
    sold = finance_dds._orders(conn, cfg)
    sources = finance_dds._sources(conn)
    cards = finance_dds._receipts(conn, set(sold), sources)
    how = finance_dds._cards(conn, set(sold), sources)               # the prepayment, a carrier, «наличные на точке» — as ДДС sees them
    from . import b2b_money
    b2b_names = {r[0] for r in conn.execute("SELECT p.name FROM point p JOIN b2b_point b ON b.point_id = p.id")}
    b2b_orders = b2b_money.counted_orders(conn)                       # the same set ДДС takes from b2b_money (from «Считать с»)
    cols: Dict[str, str] = {}
    rows: Dict[str, dict] = {}
    for order_id, o in sorted(sold.items(), key=lambda x: (x[1]["day"], x[0])):
        if not (start <= o["day"] <= end) or not o["point"] or o["point"] in b2b_names:
            continue
        key, label = _bucket(o["day"], step)
        cols.setdefault(key, label)
        amount = round(o["revenue"], 2)
        card = round(min(cards.get(order_id, 0.0), amount), 2)
        rest = round(amount - card, 2)
        h = how.get(order_id, {})
        other, word = 0.0, ""
        if order_id in b2b_orders:                  # a B2B client's order: paid by the client (b2b_money), not cash
            other, word = rest, "B2B-клиент"
        elif h.get("tk"):                                             # sent by a carrier: the wallet of ТК, not the point's cash
            other, word = rest, "ТК"
        elif h.get("prepay") and not h.get("cash"):                   # a prepayment not on a card of the list: the wallet of prepayments
            other, word = round(min(rest, max(h["prepay"] - card, 0.0)), 2), "предоплата"
        cash = round(rest - other, 2)
        row = rows.setdefault(o["point"], {"point": o["point"], "cells": {}, "total": 0.0, "count": 0, "cash": 0.0, "card": 0.0, "other": 0.0,
                                           "orders": []})
        row["cells"][key] = round(row["cells"].get(key, 0.0) + amount, 2)
        row["total"] = round(row["total"] + amount, 2)
        row["count"] += 1
        row["card"] = round(row["card"] + card, 2)
        row["cash"] = round(row["cash"] + cash, 2)
        row["other"] = round(row["other"] + other, 2)
        row["orders"].append({"day": o["day"], "order_id": order_id, "amount": amount, "card": card, "cash": cash, "other": other, "word": word})
    ordered = sorted(rows.values(), key=lambda r: (-r["total"], r["point"]))
    total_cells = {k: round(sum(r["cells"].get(k, 0.0) for r in ordered), 2) for k in cols}
    return {"step": step, "cols": [{"key": k, "label": cols[k]} for k in sorted(cols)], "rows": ordered,
            "total": {"cells": total_cells, "total": round(sum(r["total"] for r in ordered), 2), "count": sum(r["count"] for r in ordered)}}


def payouts(conn, kassa_result: dict) -> List[dict]:
    """«Выплаты точкам — кто сколько взял» of the period: the rows of Касса on the line of the points' payouts."""
    names = {int(r[0]): r[1] for r in conn.execute("SELECT id, name FROM point")}
    out = []
    for x in kassa_result["rows"]:
        if x["line"] == OUT_POINTS:
            r = x["row"]
            how = "сняла с кассы сама" if "сняли с кассы" in (r.get("comment") or "") else "рассчитал офис"
            out.append({"day": r["day"], "point": names.get(r.get("point_id") or 0, r.get("comment") or ""), "how": how, "amount": -x["amount"]})
    return out
