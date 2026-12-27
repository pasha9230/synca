"""«Вернули клиенту» (the owner 2026-12-16, memory/decisions.md): the client's money taken on a card («Получено на карту» tied to an order)
for an order then cancelled, deleted or returned to the supplier — or more than the order sold for (a partial sale) — given back to the
client.

- Who gave it back: the one who took it on his card (by default) — his debt to Касса lessens («Должны кассе», money_cash.debtors; «на
  руках» of «Деление прибыли», finance_split); or Касса — Касса lessens, his debt stays. A receiver whose card is Касса (the holder of the
  assets, a card bound to «Общая касса») always gives back from Касса. A B2B partner «Пункт B2B-партнёра» is not here (its cash: b2b_cash).
- In ДДС it is the client's money going back: a row «Вернули клиенту» of the kind «приход» with a sum below 0 from the wallet the transfer
  lies in (finance_ledger.entries) — no expense of the business, never in the profit nor in the split's shares. The transfers of an order
  are counted less what was given back (finance_dds._receipts): an order sold later is not taken as paid by money given back.
- How much: the transfers of the order (from «Считать с» of ДДС; those of the orders merged into it with it) − what its live sales took (the
  sum of the sales, at most the transfers) − what was given back already; of one receiver — never more than he took less what he gave back.
  An order still in work gives nothing back here; «На ОТХ», «Согласование возврата», «На возврат» are not in work (the owner 2026-12-16).
- The day: not after today, not before «Считать с», not in a closed period (finance.check_open). «Отменить» while the period is open.
- A prepayment left in CASH at the point (order_prepay «cash», the owner 2026-12-16) of such an order: the same — the task, the plaque, the
  button. The point keeps the client's cash (ДДС takes it only with a sale): until given back it is the point's debt to Касса (cash_debts
  → money_cash.debtors), given back by the point from it — the debt lessens; never a row of ДДС, never Касса, never the split. Or (the
  owner 2026-12-17) the point handed that cash over to Касса («Сдал в кассу») and Касса gave it back: «Кто вернул: Касса» — the point's
  debt for it stays as it was (its hand-over pays it), Касса lessens (a transfer of ДДС «Общая касса» → the point's wallet: the cash
  leaves Касса, no income nor expense), «Касса должна точке» never comes; the split — the same.
- The orders merged (the owner 2026-12-16, variant «а»): the refunds count for the whole group (allocated): a transfer of a merged order
  changed after a refund never brings «Предоплата» back nor a second income into ДДС.
The function «cash_refund» of «Роли и права» (the administrator by default), as «Сдал в кассу». Nothing written before is rewritten."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import finance, form_once
from .finance import _event, _money, _ru_day, check_amount, check_comment, check_day
from .money_cash import CENT, CashError

ARTICLE = "Вернули клиенту"
FIELDS = ("id", "day", "order_id", "receiver", "from_kassa", "amount", "comment", "author", "created_at", "deleted_at", "deleted_by", "prepay_was", "way")
CASH = "cash"                           # money_refund.way: the prepayment left in cash at the point ("" — a transfer on a card)
# the stages whose client's money may be given back; «На ОТХ», «Согласование возврата», «На возврат» — until «Вернули поставщику» too, when
# the client paid (the owner 2026-12-16)
STAGES = {"cancel": "отменён", "return": "вернули поставщику", "oth": "на ОТХ", "return_agree": "на согласовании возврата",
          "return_given": "на возврате"}


def refunds(conn, start: str = "2000-01-01", end: str = "2100-01-01", with_deleted: bool = False, way: Optional[str] = None) -> List[dict]:
    """The refunds of the days; `way` "" — of transfers on a card only, CASH — of the cash left at the point only, None — all."""
    sql = "SELECT %s FROM money_refund WHERE day BETWEEN ? AND ?%s" % (", ".join(FIELDS), "" if with_deleted else " AND deleted_at = ''")
    args: list = [start, end]
    if way is not None:
        sql += " AND way = ?"
        args.append(way)
    rows = conn.execute(sql + " ORDER BY day, id", args)
    return [dict(zip(FIELDS, r)) for r in rows]


def by_order(conn) -> Dict[int, float]:
    """For finance_dds._receipts: the order (as stored: the one the transfers count with) → what was given back of its transfers (the cash
    left at the point is no transfer: never here)."""
    out: Dict[int, float] = {}
    for order_id, amount in conn.execute("SELECT order_id, amount FROM money_refund WHERE deleted_at = '' AND way = ''"):
        out[int(order_id)] = out.get(int(order_id), 0.0) + float(amount)
    return out


def by_receiver(conn, start: str, end: str, skip) -> Dict[str, float]:
    """For «На руках» of «Деление прибыли»: what each receiver gave back himself (not from Касса) in the period (`skip`: days not counted).
    The cash left at a point is on nobody's hands there: its refunds are not here."""
    out: Dict[str, float] = {}
    for r in refunds(conn, start, end, way=""):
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


# ---- the cash left at the point (the owner 2026-12-16) --------------------------------------------------------------------------------------

def _point_keys(conn) -> Dict[int, str]:
    """Point → its key of «Получатели денег» (finance_recipients._base): the login of its active manager (the first), else «point:<id>»."""
    from . import finance_recipients, users
    out: Dict[int, str] = {}
    for (pid,) in conn.execute("SELECT id FROM point"):
        out[int(pid)] = finance_recipients.POINT + str(pid)
    managers = sorted((u["login"], u["point_id"]) for u in users.list_users(conn) if u["role"] == "point" and u["active"] and u["point_id"] is not None)
    for login, pid in reversed(managers):
        if int(pid) in out:
            out[int(pid)] = login
    return out


def _was(r: dict) -> dict:
    try:
        got = json.loads(r.get("prepay_was") or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


def _cash_cards(conn, start: str) -> Dict[int, dict]:
    """The cards whose client left a prepayment in cash at the point (order_prepay «cash»), live or in «Удалённые»: card → {"amount" (what
    the client left: the sum now + what «Вернули клиенту» took off it), "point_id", "day" (the day the order was made: the client's cash came then — a day that never moves)}. A card
    made before the counting began is left out (its money is in the balances typed for that day, as finance_dds)."""
    taken: Dict[int, float] = {}
    point_of: Dict[int, Optional[int]] = {}
    for r in refunds(conn, way=CASH):
        for cid, old in _was(r).items():
            if str(cid).isdigit():
                taken[int(cid)] = taken.get(int(cid), 0.0) + float(old.get("amount", 0)) - float(old.get("now", 0))
                point_of.setdefault(int(cid), old.get("point_id"))
    ids = {int(r[0]) for r in conn.execute("SELECT order_id FROM order_prepay WHERE way = ?", (CASH,))} | set(taken)
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out: Dict[int, dict] = {}
    rows = conn.execute("SELECT c.id, c.prepay, c.prepay_amount, c.point_id, c.created_at, c.entered_at, COALESCE(p.way, '') FROM order_card c "
                        "LEFT JOIN order_prepay p ON p.order_id = c.id WHERE c.id IN (%s)" % marks, sorted(ids))
    live = set()
    for cid, prepay, amount, pid, created, entered, way in rows:
        live.add(int(cid))
        now = float(amount or 0) if prepay and way == CASH else 0.0
        out[int(cid)] = {"amount": round(now + taken.get(int(cid), 0.0), 2), "point_id": pid if pid is not None else point_of.get(int(cid)),
                         "day": str(created or "")[:10], "created": str(created or "")}
    gone = sorted(ids - live)
    if gone:
        ways = {int(r[0]): r[1] for r in conn.execute("SELECT order_id, way FROM order_prepay WHERE order_id IN (%s)" % ",".join("?" * len(gone)), gone)}
        for rid, data, deleted in conn.execute("SELECT record_id, data, deleted_at FROM deleted_record WHERE kind = 'order' AND "
                                               "COALESCE(restored_at, '') = '' AND record_id IN (%s) ORDER BY id" % ",".join("?" * len(gone)), gone):
            try:
                card = (json.loads(data) or {}).get("card") or {}
            except ValueError:
                continue
            now = float(card.get("prepay_amount") or 0) if card.get("prepay") and ways.get(int(rid)) == CASH else 0.0
            pid = card.get("point_id")
            out[int(rid)] = {"amount": round(now + taken.get(int(rid), 0.0), 2), "point_id": pid if pid is not None else point_of.get(int(rid)),
                             "day": str(card.get("created_at") or "")[:10], "created": str(card.get("created_at") or "")}
    return {cid: c for cid, c in out.items() if c["amount"] >= CENT and c["point_id"] is not None and c["created"][:10] >= start}


def _any_cash(conn) -> bool:
    return bool(conn.execute("SELECT 1 FROM order_prepay WHERE way = ? LIMIT 1", (CASH,)).fetchone()
                or conn.execute("SELECT 1 FROM money_refund WHERE way = ? LIMIT 1", (CASH,)).fetchone())


def _state(conn, main_login: str, order_id: Optional[int] = None) -> List[dict]:
    """Every order (as its transfers count: the one the orders are merged into) the client paid for, with what may be given back:
    [{order_id, why (None: in work — nothing), revenue, day, card: {receiver: took}, card_back: {receiver: given back}, cash: {receiver
    (the point): left in cash}, cash_back}]. Reads only."""
    from . import finance_dds, money_cash, order_partial
    cfg = money_cash.settings(conn)
    sources = finance_dds._sources(conn)
    took: Dict[int, Dict[str, float]] = {}
    for oid, receiver, amount in conn.execute("SELECT order_id, receiver, amount FROM finance_card_receipt WHERE deleted_at = '' AND order_id IS NOT NULL "
                                              "AND day >= ?", (cfg["start"],)):
        target = sources.get(int(oid), int(oid))
        if order_id is not None and target != int(order_id):
            continue
        took.setdefault(target, {})
        took[target][receiver] = took[target].get(receiver, 0.0) + float(amount)
    cash: Dict[int, Dict[str, float]] = {}
    days: Dict[int, str] = {}
    keys = None
    for cid, c in sorted((_cash_cards(conn, cfg["start"]) if _any_cash(conn) else {}).items()):
        target = sources.get(cid, cid)
        if order_id is not None and target != int(order_id):
            continue
        keys = keys if keys is not None else _point_keys(conn)
        key = keys.get(int(c["point_id"]))
        if key is None:
            continue
        cash.setdefault(target, {})
        cash[target][key] = round(cash[target].get(key, 0.0) + c["amount"], 2)
        if cid == target or target not in days:
            days[target] = c["day"]
    if not took and not cash:
        return []
    back: Dict[int, Dict[str, float]] = {}
    cash_back: Dict[int, Dict[str, float]] = {}
    for r in refunds(conn):
        target = sources.get(int(r["order_id"]), int(r["order_id"]))
        into = cash_back if r["way"] == CASH else back
        into.setdefault(target, {})
        into[target][r["receiver"]] = into[target].get(r["receiver"], 0.0) + float(r["amount"])
    sold = finance_dds._orders(conn, dict(finance_dds.settings(conn), auto_from="2000-01-01"))
    rests = order_partial.origins(conn)                          # a rest of a partial issue → its first order
    rest_stage = _stage_of(conn, set(rests))
    busy = {first for rest, first in rests.items() if rest in rest_stage and rest_stage[rest] not in ("done", "shipped", *STAGES)}
    targets = set(took) | set(cash)
    stages = _stage_of(conn, targets)
    out = []
    for target in sorted(targets):
        revenue = round(sold[target]["revenue"], 2) if target in sold else 0.0
        if target not in stages:
            why = "заказ удалён"
        elif stages[target] in STAGES:
            why = "заказ " + STAGES[stages[target]]
        elif revenue >= CENT and target not in busy:            # a rest of its partial issue in work: the excess may be its prepayment
            why = "продано на %s" % _money(revenue)
        else:
            why = None                                           # an order in work: its money is still its prepayment
        out.append({"order_id": target, "why": why, "revenue": revenue, "day": days.get(target, ""), "card": took.get(target, {}),
                    "card_back": back.get(target, {}), "cash": cash.get(target, {}), "cash_back": cash_back.get(target, {})})
    return out


def _cash_covered(s: dict) -> float:
    """What of the cash left at the point the sale took (finance_dds: the transfers first, the prepayment then)."""
    card = round(sum(s["card"].values()), 2)
    return round(max(0.0, min(sum(s["cash"].values()), s["revenue"] - card)), 2)


def open_sums(conn, main_login: str = "owner", order_id: Optional[int] = None, group: str = "") -> List[dict]:
    """What may be given back now: [{order_id, receiver (the key of «Получено на карту»; for the cash — the point), way ("" — a transfer on
    a card, CASH — a prepayment left in cash at the point), group, label, kind (money_cash.roles: "kassa" / "point" / "person"), why
    (deleted / cancelled / returned / sold for less), took, sold (what the sales took of it), refunded, left (of the order and way),
    available (of this receiver: ≤ left)}] — of one order or of one receiver's group (the row of «Должны кассе»), the biggest first. Reads
    only."""
    from . import money_cash
    states = _state(conn, main_login, order_id)
    if not states:
        return []
    found = money_cash.roles(conn, main_login)
    out = []
    for s in states:
        if s["why"] is None:
            continue
        for way, per, given, covered in (("", s["card"], s["card_back"], round(min(sum(s["card"].values()), s["revenue"]), 2)),
                                          (CASH, s["cash"], s["cash_back"], _cash_covered(s) if s["cash"] else 0.0)):
            if not per:
                continue
            total = round(sum(per.values()), 2)
            left = round(total - covered - sum(given.values()), 2)
            if left < CENT:
                continue
            for receiver, amount in sorted(per.items()):
                role = money_cash._receiver_role(found, receiver)
                if role["kind"] == "b2b" or (way == CASH and role["kind"] == "kassa") or (group and role["key"] != group and receiver != group):
                    continue                                     # a point bound to «Общая касса» by hand: its cash is Касса's, no debt to lessen
                mine = round(min(amount - given.get(receiver, 0.0), left), 2)
                if mine < CENT:
                    continue
                out.append({"order_id": s["order_id"], "receiver": receiver, "way": way, "group": role["key"], "label": role["label"],
                            "kind": role["kind"], "why": s["why"], "took": round(amount, 2), "sold": covered,
                            "refunded": round(given.get(receiver, 0.0), 2), "left": left, "available": mine})
    return sorted(out, key=lambda x: (-x["available"], x["order_id"]))


def cash_debts(conn, main_login: str = "owner", end: str = "2100-01-01") -> List[dict]:
    """For «Должны кассе» (money_cash.debtors): the client's cash a point keeps for an order no longer in work (the owner 2026-12-16: given
    back, it lessens the point's debt — so it is the point's debt until then). [{receiver (the point), order_id, day, amount, why}]: while
    the order is not in work — what the client left there less what the sale took (at least what was given back); back in work — only what
    was given back (its refunds then make 0). The refunds themselves are money_cash's rows «Вернули клиенту» — those by Касса (2026-12-17)
    never lessen the point's debt (its hand-over «Сдал в кассу» pays it; `by_kassa`: what Касса gave back). Of the days up to `end`."""
    if not _any_cash(conn):
        return []                                                # no cash prepayment at all (most bases): nothing is counted
    from . import money_cash
    cfg = money_cash.settings(conn)
    first_back: Dict[tuple, str] = {}
    by_kassa: Dict[tuple, float] = {}
    by_point: Dict[tuple, float] = {}
    for r in refunds(conn, way=CASH):
        k = (int(r["order_id"]), r["receiver"])
        first_back[k] = min(first_back.get(k, r["day"]), r["day"])
        into = by_kassa if r["from_kassa"] else by_point
        into[k] = into.get(k, 0.0) + float(r["amount"])
    from . import finance_dds
    sources = finance_dds._sources(conn)
    first = {(sources.get(o, o), rec): d for (o, rec), d in first_back.items()}
    kassa_back: Dict[tuple, float] = {}
    for (o, rec), v in by_kassa.items():
        kassa_back[(sources.get(o, o), rec)] = kassa_back.get((sources.get(o, o), rec), 0.0) + v
    point_back: Dict[tuple, float] = {}
    for (o, rec), v in by_point.items():
        point_back[(sources.get(o, o), rec)] = point_back.get((sources.get(o, o), rec), 0.0) + v
    handed = handed_cash(conn)
    out = []
    for s in _state(conn, main_login):
        if not s["cash"]:
            continue
        covered = _cash_covered(s)
        for receiver, amount in sorted(s["cash"].items()):
            share = round(min(amount, covered), 2)
            covered = round(covered - share, 2)
            back = round(s["cash_back"].get(receiver, 0.0), 2)
            base = max(round(amount - share, 2), back) if s["why"] is not None else back
            # what its hand-over («Сдал в кассу») paid of this cash stays the point's received (2026-12-17): back in work or sold — no
            # «Касса должна точке»
            # (+ what the point gave back itself: its refunds are its own rows of «Должны кассе», the hand-over paid only the rest)
            locked = handed.get((s["order_id"], receiver), 0.0)
            locked = round(min(locked + point_back.get((s["order_id"], receiver), 0.0), amount), 2) if locked >= CENT else 0.0
            owed = max(base, locked)
            if owed < CENT:
                continue
            days = [d for d in (s["day"] if s["why"] is not None or locked >= CENT else "", first.get((s["order_id"], receiver), "")) if d]
            day = max(min(days) if days else cfg["start"], cfg["start"])
            if day > end:
                continue
            out.append({"receiver": receiver, "order_id": s["order_id"], "day": day, "amount": owed,
                        "why": s["why"] or "заказ снова в работе", "by_kassa": round(kassa_back.get((s["order_id"], receiver), 0.0), 2),
                        "locked": locked, "in_kassa": locked >= CENT and base < locked - CENT})
    return out


def handed_cash(conn) -> Dict[tuple, float]:
    """(order as the transfers count, the point) → what its live hand-overs paid of the client's cash it kept (money_handover_cash)."""
    rows = conn.execute("SELECT c.order_id, c.receiver, SUM(c.amount) FROM money_handover_cash c JOIN money_handover h ON h.id = c.handover_id "
                        "WHERE h.deleted_at = '' GROUP BY c.order_id, c.receiver")
    return {(int(o), rec): round(float(v), 2) for o, rec, v in rows}


def kassa_kept(conn) -> Dict[int, float]:
    """For Касса (money_cash.classify): order (as the transfers count) → the client's cash prepayment the point handed over («Сдал в кассу»)
    while the order was not in work, less what Касса gave back of it — already in Касса: its sale never takes it into Касса again
    (the owner 2026-12-17)."""
    handed: Dict[int, float] = {}
    for (oid, _rec), v in handed_cash(conn).items():
        handed[oid] = handed.get(oid, 0.0) + v
    if not handed:
        return {}
    from . import finance_dds
    sources = finance_dds._sources(conn)
    for r in refunds(conn, way=CASH):
        oid = sources.get(int(r["order_id"]), int(r["order_id"]))
        if r["from_kassa"] and oid in handed:
            handed[oid] -= float(r["amount"])
    return {o: round(v, 2) for o, v in handed.items() if v >= CENT}


def check_covered(conn, order_id, receiver: str) -> None:
    """After a transfer of «Получено на карту» is changed or deleted (finance.update_receipt / delete_receipt): what the receiver still has
    on the card for the order (and the orders merged into it, from «Считать с») is never below what he gave back — else refused."""
    from . import finance_dds, money_cash
    sources = finance_dds._sources(conn)
    target = sources.get(int(order_id), int(order_id))
    ids = [o for o, t in sources.items() if t == target] + [target]
    marks = ",".join("?" * len(ids))
    back = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM money_refund WHERE deleted_at = '' AND way = '' AND receiver = ? "
                              "AND order_id IN (%s)" % marks, [receiver] + ids).fetchone()[0])
    if back < CENT:
        return
    took = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE deleted_at = '' AND receiver = ? AND day >= ? "
                              "AND order_id IN (%s)" % marks, [receiver, money_cash.settings(conn)["start"]] + ids).fetchone()[0])
    if took < back - CENT:
        raise CashError("По заказу №%d отмечено «Вернули клиенту» %s: на карте останется меньше. Сначала отмените «Вернули клиенту» "
                        "(«Финансы → Деньги»)." % (target, _money(back)))


def _way(value) -> str:
    return CASH if str(value or "").strip() == CASH else ""


def available(conn, order_id: int, receiver: str, main_login: str = "owner", way: str = "") -> Optional[dict]:
    way = _way(way)
    return next((x for x in open_sums(conn, main_login, order_id=int(order_id)) if x["receiver"] == receiver and x["way"] == way), None)


def preview(conn, order_id, receiver, amount, from_kassa, main_login: str = "owner", way: str = "") -> dict:
    """«Было → станет»: {"who", "what" ("долг кассе" / "касса"), "was", "will"} — the debt of the receiver to Касса, or Касса (today). The
    cash left at the point is given back by the point from it: its debt lessens, never Касса."""
    from . import money_cash
    item = available(conn, int(order_id), str(receiver), main_login, way)
    if item is None:
        raise CashError("По этому заказу нечего возвращать: деньги уже засчитаны в продажу или возвращены.")
    value = check_amount(amount)
    if value > item["available"] + CENT:
        raise CashError("Больше, чем можно вернуть: %s." % _money(item["available"]))
    kassa_side = bool(from_kassa) or (item["way"] != CASH and item["kind"] == "kassa")
    if kassa_side:
        k = money_cash.settings(conn)
        now = money_cash.kassa(conn, k["start"], "2100-01-01", "", main_login)["after"]
        return {"who": "Касса", "what": "в кассе", "was": now, "will": round(now - value, 2), "item": item, "from_kassa": True, "way": item["way"]}
    was = money_cash.owed_of(conn, item["group"], "2100-01-01", main_login)
    return {"who": item["label"], "what": "долг кассе", "was": was, "will": round(was - value, 2), "item": item, "from_kassa": False,
            "way": item["way"]}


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


def add_refund(conn, order_id, receiver, day, amount, from_kassa, comment, now: str, author: str, today: str, main_login: str = "owner",
               way: str = "", once: str = "") -> int:
    """«Вернули клиенту»: never more than may be given back (open_sums), never a day after today, before the counting starts or in a
    closed period. `way` CASH: the prepayment left in cash at the point, given back by the point (`from_kassa`: by Касса, the point having
    handed it over — 2026-12-17). Not committed: the caller commits."""
    from . import money_cash
    cfg = money_cash.settings(conn)
    try:
        oid = int(str(order_id).strip().lstrip("№"))
    except ValueError:
        raise CashError("Заказ: нужен номер.") from None
    key = str(receiver or "").strip()
    way = _way(way)
    day = check_refund_day(conn, day, today, cfg)
    value = check_amount(amount)
    note = check_comment(comment)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                       # counted and written under one lock: never more than may be given back
    try:
        form_once.take(conn, once, now)                   # a double press of a part: the key of the form
        check_refund_day(conn, day, today, cfg)           # again under the lock: a period closed meanwhile refuses
        item = available(conn, oid, key, main_login, way)
        if item is None:
            raise CashError("По заказу №%d нечего возвращать от этого получателя: деньги засчитаны в продажу, уже возвращены или заказ ещё в работе."
                            % oid)
        if value > item["available"] + CENT:
            raise CashError("Больше, чем можно вернуть: %s." % _money(item["available"]))
        kassa_side = bool(from_kassa) or (way != CASH and item["kind"] == "kassa")
        was = _prepay_take(conn, oid, value, now, author, way, point_key=key if way == CASH else None)
        cur = conn.execute("INSERT INTO money_refund (day, order_id, receiver, from_kassa, amount, comment, author, created_at, prepay_was, way) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?)", (day, oid, key, 1 if kassa_side else 0, value, note, author, now,
                                                            json.dumps(was, ensure_ascii=False) if was else "", way))
        whom = ("из кассы (наличные предоплаты точки %s, сданные в кассу)" % item["label"] if way == CASH else "из кассы") if kassa_side else ("вернула точка %s из наличных предоплаты" % item["label"] if way == CASH else "вернул(а) " + item["label"])
        text = "Вернули клиенту: заказ №%d — %s, %s, %s%s" % (oid, _money(value), _ru_day(day), whom, (" · " + note) if note else "")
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
    receiver) or of «Общая касса» (from Касса; the holder's own card — his wallet). The cash left at the point never came into ДДС (it
    comes with the sale only): its refunds by the point are no rows; given back by Касса (2026-12-17) — a transfer «Общая касса» → the
    wallet of the point (where its hand-over came from): no income, Касса lessens."""
    from . import finance_ledger as fl, finance_recipients, money_cash
    rows = refunds(conn, start, end, way="") + [r for r in refunds(conn, start, end, way=CASH) if r["from_kassa"]]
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
    handed = None
    for r in rows:
        if r["way"] == CASH:                                     # the point's cash given back by Касса (2026-12-17): it leaves Касса
            # into the wallet its hand-over of the cash came from: the wallet of the day of its last such hand-over by then (else the refund's day)
            if handed is None:
                parts = money_cash.point_cash_parts(conn, main_login, found=found)
                handed = [(money_cash._receiver_role(found, h["receiver"])["key"], h["day"]) for h in money_cash.handovers(conn)
                          if parts.get(h["id"], 0.0) >= CENT]
            group = money_cash._receiver_role(found, r["receiver"])["key"]
            days = [d for g, d in handed if g == group and d <= r["day"]]
            day = max(days) if days else r["day"]
            auto = None if finance_recipients.closed_before_auto(conn, day) else rc["auto"]
            wallet = finance_recipients.wallet_for(r["receiver"], login_owner, rc["kept"], rc["resolved"], auto) or fl.NONE
            out.append({"src": "refund", "id": r["id"], "day": r["day"], "kind": "transfer", "amount": round(float(r["amount"]), 2),
                        "article": ARTICLE, "account": "", "from": fl.COMMON, "to": wallet, "order_id": r["order_id"], "comment": r["comment"],
                        "file_id": None, "author": r["author"], "in_dds": True, "note": "«Вернули клиенту» из кассы: наличные предоплаты точки",
                        "receiver": r["receiver"], "from_kassa": True, "cash": True})
            continue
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


def _members(conn, order_id: int) -> List[int]:
    """The whole group of the order (whichever of it is given): the order it counts with first, then the orders merged into it."""
    from . import finance_dds
    sources = finance_dds._sources(conn)
    return _group(conn, sources.get(int(order_id), int(order_id)))


def refunded_of(conn, order_id: int, receiver: Optional[str] = None) -> float:
    """What was given back (live) of the transfers of this order's group (the order it counts with and the orders merged into it)."""
    ids = _members(conn, order_id)
    sql = "SELECT COALESCE(SUM(amount), 0) FROM money_refund WHERE deleted_at = '' AND way = '' AND order_id IN (%s)" % ",".join("?" * len(ids))
    args: list = list(ids)
    if receiver is not None:
        sql += " AND receiver = ?"
        args.append(receiver)
    return round(float(conn.execute(sql, args).fetchone()[0]), 2)


def allocated(conn, order_id: int) -> Dict[str, float]:
    """The owner 2026-12-16 (variant «а»): the refunds of merged orders count for the whole group. What of them falls on the transfers of
    THIS order: {receiver: sum} — each receiver's refunds of the group lie on its transfers of the group in turn (the order counted with
    first, then the merged ones), never more than an order's transfers. One order alone — all its refunds (as before). So a transfer of a
    merged order changed after a refund never brings the given back money back into its «Предоплата» (finance.order_total)."""
    if not conn.execute("SELECT 1 FROM money_refund WHERE deleted_at = '' AND way = '' LIMIT 1").fetchone():
        return {}                                                       # no refund at all (most bases): nothing to count
    ids = _members(conn, order_id)
    marks = ",".join("?" * len(ids))
    back: Dict[str, float] = {}
    for receiver, amount in conn.execute("SELECT receiver, SUM(amount) FROM money_refund WHERE deleted_at = '' AND way = '' AND order_id IN (%s) "
                                         "GROUP BY receiver" % marks, ids):
        back[receiver] = float(amount)
    if not back:
        return {}
    got: Dict[tuple, float] = {}
    for oid, receiver, amount in conn.execute("SELECT order_id, receiver, SUM(amount) FROM finance_card_receipt WHERE deleted_at = '' AND "
                                              "order_id IN (%s) GROUP BY order_id, receiver" % marks, ids):
        got[(int(oid), receiver)] = float(amount)
    out: Dict[str, float] = {}
    for receiver, left in back.items():
        for oid in ids:
            take = min(got.get((oid, receiver), 0.0), left)
            left -= take
            if oid == int(order_id) and take >= CENT:
                out[receiver] = round(take, 2)
    return out


def _prepay_take(conn, order_id: int, value: float, now: str, author: str, way: str = "", only=None,
                 point_key: Optional[str] = None) -> Dict[str, dict]:
    """The refund of `value`: «Сумма предоплаты» of the cards of the group lessens by it — for a transfer (`way` "") the cards of a
    prepayment by a card or not said (those with transfers first), for the cash left at the point (CASH) the cards of «Наличные — оставил на
    точке»; at 0 the tick «Предоплата» is taken off (the receipt of «Получено на карту» stays, no longer bound to the prepayment: given back
    is not deleted). So a cancelled order back in work never makes ДДС take the prepayment again. `only`: these cards only (a deleted order
    restored); `point_key`: the cash of the cards of this point only (the point that gives it back). Returns what each card was ({id: {...}})
    for «Отменить»."""
    from . import order_prepay, orders
    ways = (CASH,) if way == CASH else PREPAY_WAYS
    keys = _point_keys(conn) if point_key else {}
    left, out = round(float(value), 2), {}
    group = _group(conn, order_id)
    if way != CASH:                                     # the cards with transfers first: the refund lies on them (allocated)
        paid = {int(r[0]) for r in conn.execute("SELECT DISTINCT order_id FROM finance_card_receipt WHERE deleted_at = '' AND order_id IN (%s)"
                                                % ",".join("?" * len(group)), group)}
        group = [c for c in group if c in paid] + [c for c in group if c not in paid]
    for cid in group:
        if left < CENT:
            break
        if only is not None and cid not in only:
            continue
        row = conn.execute("SELECT prepay, prepay_amount, point_id FROM order_card WHERE id = ?", (cid,)).fetchone()
        if row is None or not row[0] or float(row[1] or 0) < CENT:
            continue
        got = order_prepay.get(conn, cid)
        if got["way"] not in ways or (point_key and keys.get(row[2]) != point_key):
            continue
        amount = round(float(row[1]), 2)
        take = round(min(amount, left), 2)
        rest = round(amount - take, 2)
        left = round(left - take, 2)
        mark = finance._mark(conn, cid)                  # the sum the transfers wrote (finance.sync_order): it follows the money left
        out[str(cid)] = {"prepay": 1, "amount": amount, "way": got["way"], "receiver": got["receiver"], "receipt_id": got["receipt_id"],
                         "full": int(got["full"]), "now": rest, "mark": mark}
        if way == CASH:
            out[str(cid)]["point_id"] = row[2]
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


def after_restore(conn, order_id: int, now: str, author: str) -> None:
    """A deleted order restored (trash.restore_order): a refund made while it was deleted could not lessen its «Предоплата» (there was no
    card) — now it does, so ДДС never takes the given back money again at a sale. Not committed (the caller commits)."""
    oid = int(order_id)
    for r in refunds(conn):
        if oid not in _members(conn, int(r["order_id"])):
            continue
        was = _was(r)
        done = sum(float(v.get("amount", 0)) - float(v.get("now", 0)) for v in was.values())
        rest = round(float(r["amount"]) - done, 2)
        if rest < CENT or str(oid) in was:
            continue
        more = _prepay_take(conn, int(r["order_id"]), rest, now, author, r["way"], only={oid},
                            point_key=r["receiver"] if r["way"] == CASH else None)
        if more:
            was.update(more)
            conn.execute("UPDATE money_refund SET prepay_was = ? WHERE id = ?", (json.dumps(was, ensure_ascii=False), r["id"]))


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
