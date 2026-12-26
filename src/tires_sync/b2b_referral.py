"""«B2B → Программы», «Передаёт» (the owner 2026-12-08, answer 2): a B2B partner hands its clients over to us and gets a bonus for each tyre
of their orders that ends «Выполнено» / «Отправлен в ТК» (as a point's handoff, point_payouts).

- The partner (the tick «Передаёт» of its card, the programs switched on) presses «Передать клиента» in its cabinet: the name, the phone,
  what the client wants. The office sees it in «B2B → Передачи»: «Создать заказ» (an order of the client, bound to the handoff), «Привязать
  заказ №…» (an order made another way) or «Нечего предложить».
- The bonus of a month = the tyres of the bound orders sold in the month (the live sales, the day of the sale; a reversed sale does not
  count) × the rate of the partner's level of that month. The level is by those tyres of the month itself: Старт 0–12 → 100 ₽, Партнёр
  13–30 → 150 ₽, Ключевой 31+ → 200 ₽, Флагман 72+ → 250 ₽ (every figure — a setting); the administrator may set a month's level by hand
  (a reason; the journal). The bonus is counted, never stored: a sale reversed later lowers it.
- The payouts are typed by the administrator (a sum, a day, the month it is for; «Отменить» with a reason). Owed = bonuses − payouts.
- The partner sees its handoffs, its bonuses by month and the payouts; the office — the same for every partner. Nothing here touches
  «Финансы» (a payout is a record of the B2B partner's account; the owner types the money into «Финансы» as any expense)."""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Dict, List, Optional

from . import form_once, store, users

SETTINGS_KEY = "b2b_referral"
# the owner 2026-12-08 (answer 2 and the coordinator: «Флагман» 250 ₽ approved); the threshold of «Флагман» — as its program's (72 tyres)
DEFAULTS = {"tiers": [{"code": "start", "name": "Старт", "from": 0, "rub": 100},
                      {"code": "partner", "name": "Партнёр", "from": 13, "rub": 150},
                      {"code": "key", "name": "Ключевой", "from": 31, "rub": 200},
                      {"code": "flagman", "name": "Флагман", "from": 72, "rub": 250}]}
CODES = ("start", "partner", "key", "flagman")
STATUSES = {"new": "Новая", "order": "Создан заказ", "nothing": "Нечего предложить"}
SOLD = ("done", "shipped")
TEXT_MAX = {"name": 80, "phone": 40, "need": 500, "reason": 300}
RUB_MAX = 100000
FROM_MAX = 10000
TAG = "Передал партнёр"
CENT = 0.005
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_NUMBER = re.compile(r"^\d{1,9}(?:[.,]\d{1,2})?$")


class ReferralError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


def _text(value, key: str) -> str:
    return " ".join(str(value or "").split())[:TEXT_MAX[key]]


# ---- the settings -----------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    out = json.loads(json.dumps(DEFAULTS))
    try:
        saved = json.loads(store.get_state(conn, SETTINGS_KEY) or "{}")
    except ValueError:
        saved = {}
    if isinstance(saved, dict) and isinstance(saved.get("tiers"), list):
        by_code = {t.get("code"): t for t in saved["tiers"] if isinstance(t, dict)}
        out["tiers"] = [dict(d, **{k: v for k, v in by_code.get(d["code"], {}).items() if k in d}) for d in out["tiers"]]
    return out


def save_settings(conn, form, now: str, author: str) -> bool:
    """The rates and the thresholds of the levels (tyres of the month). The journal: b2b_referral_settings."""
    was = settings(conn)
    tiers = []
    for i, t in enumerate(was["tiers"]):
        code = t["code"]
        rub = str(form.get("rub_" + code) or "").strip().replace(" ", "")
        if not rub.isdigit() or int(rub) > RUB_MAX:
            raise ReferralError("Бонус за шину: целое число рублей от 0 до %d." % RUB_MAX, "rub_" + code)
        low = 0
        if i:
            raw = str(form.get("from_" + code) or "").strip()
            if not raw.isdigit() or not 1 <= int(raw) <= FROM_MAX:
                raise ReferralError("Порог уровня: целое число шин от 1.", "from_" + code)
            low = int(raw)
        tiers.append(dict(t, **{"from": low, "rub": int(rub)}))
    for i in range(1, len(tiers)):
        if not tiers[i - 1]["from"] < tiers[i]["from"]:
            raise ReferralError("Пороги уровней должны расти.", "from_" + tiers[i]["code"])
    new = {"tiers": tiers}
    if new == was:
        return False
    store.set_state(conn, SETTINGS_KEY, json.dumps(new, ensure_ascii=False))
    store.write_audit(conn, now, author, "b2b_referral_settings", {"was": was, "now": new})
    return True


def tier_by_count(s: dict, tyres: int) -> dict:
    found = s["tiers"][0]
    for t in s["tiers"]:
        if tyres >= int(t["from"]):
            found = t
    return found


def tier_info(s: dict, code: str) -> dict:
    return next((t for t in s["tiers"] if t["code"] == code), s["tiers"][0])


# ---- who may hand over ------------------------------------------------------------------------------------------------------------

def may_hand(conn, login: str) -> bool:
    """The client may «Передать клиента»: «Передаёт клиентов» is on in its card — the switch alone gives the section (the owner 2026-12-26:
    «включён тумблер, а в кабинете ничего»; before, the switch of «B2B → Программы» had to be on too). The bonus of a tyre is the levels'
    of «B2B → Передачи», unchanged."""
    from . import b2b_program
    return bool(b2b_program.models(conn, login)["hands"])


# ---- the handoffs -------------------------------------------------------------------------------------------------------------------

FIELDS = "id, login, name, phone, need, at, status, order_id, closed_at, closed_by"


def _row(r) -> dict:
    return dict(zip([f.strip() for f in FIELDS.split(",")], r), status_word=STATUSES.get(r[6], r[6]))


def get(conn, referral_id) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM b2b_referral WHERE id = ?" % FIELDS, (int(referral_id),)).fetchone()
    return _row(row) if row else None


def add(conn, login: str, form, now: str) -> int:
    """«Передать клиента» of the partner's cabinet: a phone or a name is needed. The journal: b2b_referral_new."""
    login = users.normalize(login)
    if not may_hand(conn, login):
        raise ReferralError("Передача клиентов сейчас недоступна: напишите менеджеру.")
    name, phone, need = _text(form.get("name"), "name"), _text(form.get("phone"), "phone"), _text(form.get("need"), "need")
    if len(re.sub(r"\D", "", phone)) < 10:
        raise ReferralError("Телефон клиента: не меньше 10 цифр.", "phone")
    if conn.execute("SELECT COUNT(*) FROM b2b_referral WHERE login = ? AND status = 'new'", (login,)).fetchone()[0] >= 30:
        raise ReferralError("Уже 30 передач ждут ответа: дождитесь, пока менеджер их разберёт.")
    cur = conn.execute("INSERT INTO b2b_referral (login, name, phone, need, at, status) VALUES (?, ?, ?, ?, ?, 'new')",
                       (login, name, phone, need, now))
    store.write_audit(conn, now, login, "b2b_referral_new", {"login": login, "referral": cur.lastrowid, "name": name})
    return int(cur.lastrowid)


def listing(conn, status: str = "", login: str = "", limit: int = 300) -> List[dict]:
    where, args = [], []
    if status:
        where.append("status = ?")
        args.append(status)
    if login:
        where.append("login = ?")
        args.append(users.normalize(login))
    sql = "SELECT %s FROM b2b_referral%s ORDER BY id DESC LIMIT ?" % (FIELDS, (" WHERE " + " AND ".join(where)) if where else "")
    return [_row(r) for r in conn.execute(sql, args + [limit])]


def new_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM b2b_referral WHERE status = 'new'").fetchone()[0]


def _open(conn, referral_id) -> dict:
    found = get(conn, referral_id)
    if found is None:
        raise ReferralError("Такой передачи нет.")
    if found["status"] != "new":
        raise ReferralError("Передача уже закрыта: %s." % found["status_word"].lower())
    return found


def _bound(conn, order_id: int) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM b2b_referral WHERE order_id = ?" % FIELDS, (int(order_id),)).fetchone()
    return _row(row) if row else None


def make_order(conn, referral_id, who: str, now: str) -> int:
    """«Создать заказ»: an order of the handed client (its name, phone, what it wants in the comment; the tag «Передал партнёр»), the
    person who made it answers for it. The handoff ends «Создан заказ». Returns the order."""
    from . import orders
    found = _open(conn, referral_id)
    partner = users.get_role(conn, found["login"]) or {}
    try:
        card_id = orders.create_card(conn, {"client_name": found["name"], "client_phone": found["phone"], "comment": found["need"],
                                            "responsible": who, "tags": TAG}, now, who, require_contact=False, commit=False)
        orders.add_event(conn, card_id, now, who, "handoff", "Передал B2B-партнёр «%s» (передача №%d)%s." % (
            partner.get("display_name") or found["login"], int(referral_id), ": " + found["need"] if found["need"] else ""))
        _close(conn, found, "order", card_id, now, who)          # commits
    except orders.OpenOrderExists as busy:
        conn.rollback()
        raise ReferralError("У клиента уже есть открытый заказ №%s: привяжите его кнопкой «Привязать заказ»." % busy.order_id)
    except Exception:
        conn.rollback()
        raise
    try:                                                        # the rules of the first stage, as for any new order
        orders._fire_rules(conn, card_id, now, ())
    except Exception:
        conn.rollback()
        import logging
        logging.getLogger("tires_sync.orders").exception("the rules of the handed order %s failed", card_id)
    return card_id


def bind_order(conn, referral_id, order_id, who: str, now: str) -> None:
    """«Привязать заказ №…»: an order made another way is the handed client's (one order — one partner)."""
    from . import orders
    found = _open(conn, referral_id)
    raw = str(order_id or "").strip().lstrip("№").strip()
    if not raw.isdigit():
        raise ReferralError("Номер заказа панели — цифрами.", "order")
    try:
        orders.get_card(conn, int(raw))
    except orders.OrderError:
        raise ReferralError("Заказа №%s нет." % raw, "order") from None
    other = _bound(conn, int(raw))
    if other is not None:
        raise ReferralError("Заказ №%s уже привязан к передаче №%d." % (raw, other["id"]), "order")
    if conn.execute("SELECT 1 FROM shop_order WHERE order_id = ?", (int(raw),)).fetchone():
        raise ReferralError("Это заказ из каталога B2B-клиента: за него бонус передачи не начисляется.", "order")
    if (orders.get_card(conn, int(raw)).get("source") or "") == "pvz":
        raise ReferralError("Этого клиента передала точка: второй бонус передачи не начисляется.", "order")
    try:
        orders.add_event(conn, int(raw), now, who, "handoff", "Привязан к передаче B2B-партнёра «%s» №%d." % (found["login"], int(referral_id)))
        _close(conn, found, "order", int(raw), now, who)
    except sqlite3.IntegrityError:
        conn.rollback()
        raise ReferralError("Заказ №%s уже привязан к другой передаче." % raw, "order") from None


def nothing(conn, referral_id, who: str, now: str) -> None:
    found = _open(conn, referral_id)
    _close(conn, found, "nothing", None, now, who)


def _close(conn, found: dict, status: str, order_id: Optional[int], now: str, who: str) -> None:
    cur = conn.execute("UPDATE b2b_referral SET status = ?, order_id = ?, closed_at = ?, closed_by = ? WHERE id = ? AND status = 'new'",
                       (status, order_id, now, who, found["id"]))
    if cur.rowcount != 1:                                       # a second press: closed a moment before
        conn.rollback()
        raise ReferralError("Передача уже закрыта.")
    store.write_audit(conn, now, who, "b2b_referral_closed", {"login": found["login"], "referral": found["id"], "status": status,
                                                              "order": order_id})          # commits


# ---- the bonuses ------------------------------------------------------------------------------------------------------------------

def _sales_of(conn, order_id: int) -> List[int]:
    row = conn.execute("SELECT sale_ids FROM order_card WHERE id = ?", (int(order_id),)).fetchone()
    try:
        return [int(i) for i in json.loads((row[0] if row else "") or "[]") if int(i) > 0]
    except (TypeError, ValueError):
        return []


def _sold(conn, order_id: int) -> Dict[str, int]:
    """Month → the pieces of the order's live sales of that month, only while the order is «Выполнено» / «Отправлен в ТК»."""
    stage = conn.execute("SELECT COALESCE(s.role, ''), COALESCE(c.source, '') FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                         "WHERE c.id = ?", (int(order_id),)).fetchone()
    if stage is None or stage[0] not in SOLD or stage[1] == "pvz":      # handed over by a point later: one bonus of a handoff only
        return {}
    ids = _sales_of(conn, order_id)
    if not ids:
        return {}
    rows = conn.execute("SELECT substr(day, 1, 7), SUM(pieces) FROM sale WHERE reversed_at IS NULL AND id IN (%s) GROUP BY 1"
                        % ",".join("?" * len(ids)), ids).fetchall()
    return {m: int(p) for m, p in rows if p}


def _manual(conn, login: str, month: str) -> Optional[dict]:
    row = conn.execute("SELECT tier, reason, at, author FROM b2b_referral_level WHERE login = ? AND month = ?", (login, month)).fetchone()
    return {"code": row[0], "reason": row[1], "at": row[2], "author": row[3]} if row else None


def months(conn, login: str, s: Optional[dict] = None) -> List[dict]:
    """The partner's bonuses by month, the newest first: tyres, the level (by the tyres or by hand), the rate, the bonus, paid, the orders."""
    s = s or settings(conn)
    login = users.normalize(login)
    per: Dict[str, dict] = {}
    from .order_arrive import below
    for (order_id,) in conn.execute("SELECT order_id FROM b2b_referral WHERE login = ? AND order_id IS NOT NULL", (login,)).fetchall():
        sold = _sold(conn, order_id)
        for rest in below(conn, order_id):                         # the part that came later («Получил частично»): the same handed client
            for month, pieces in _sold(conn, rest).items():
                sold[month] = sold.get(month, 0) + pieces
        for month, pieces in sold.items():
            got = per.setdefault(month, {"tyres": 0, "orders": []})
            got["tyres"] += pieces
            got["orders"].append({"id": int(order_id), "tyres": pieces})
    paid = {m: float(v) for m, v in conn.execute("SELECT month, SUM(amount) FROM b2b_referral_paid WHERE login = ? AND undone_at = '' GROUP BY month",
                                                 (login,))}
    for m in list(paid) + [r[0] for r in conn.execute("SELECT month FROM b2b_referral_level WHERE login = ?", (login,))]:
        per.setdefault(m, {"tyres": 0, "orders": []})
    out = []
    for month in sorted(per, reverse=True):
        hand = _manual(conn, login, month)
        tier = tier_info(s, hand["code"]) if hand else tier_by_count(s, per[month]["tyres"])
        bonus = per[month]["tyres"] * int(tier["rub"])
        out.append({"month": month, "tyres": per[month]["tyres"], "orders": per[month]["orders"], "tier": tier["code"], "name": tier["name"],
                    "rub": int(tier["rub"]), "manual": hand, "bonus": bonus, "paid": round(paid.get(month, 0.0), 2),
                    "owed": round(bonus - paid.get(month, 0.0), 2)})
    return out


def totals(conn, login: str, s: Optional[dict] = None) -> dict:
    rows = months(conn, login, s)
    bonus = sum(r["bonus"] for r in rows)
    paid = round(sum(r["paid"] for r in rows), 2)
    return {"bonus": bonus, "paid": paid, "owed": round(bonus - paid, 2), "months": rows}


def set_level(conn, login: str, month: str, code: str, reason, now: str, author: str) -> None:
    """The administrator sets the partner's level of a month by hand (a reason); `code` '' — by the tyres again. Journal: b2b_referral_level."""
    login = users.normalize(login)
    if not _MONTH.match(str(month or "")):
        raise ReferralError("Месяц: ГГГГ-ММ.", "month")
    if code and code not in CODES:
        raise ReferralError("Выберите уровень.", "tier")
    reason = _text(reason, "reason")
    if not reason:
        raise ReferralError("Напишите причину: она попадёт в журнал.", "reason")
    was = _manual(conn, login, month)
    if code:
        conn.execute("INSERT OR REPLACE INTO b2b_referral_level (login, month, tier, reason, at, author) VALUES (?, ?, ?, ?, ?, ?)",
                     (login, month, code, reason, now, author))
    else:
        conn.execute("DELETE FROM b2b_referral_level WHERE login = ? AND month = ?", (login, month))
    store.write_audit(conn, now, author, "b2b_referral_level", {"login": login, "month": month, "was": was["code"] if was else "",
                                                                "now": code, "reason": reason})


def pay(conn, login: str, form, now: str, author: str, today: str = "") -> float:
    """«Выплатить» (the administrator): a sum paid to the partner for a month, never more than owed for it. Journal: b2b_referral_paid."""
    login = users.normalize(login)
    month = str(form.get("month") or "")
    if not _MONTH.match(month):
        raise ReferralError("Выберите месяц.", "month")
    raw = str(form.get("amount") or "").strip().replace(" ", "")
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                             # never more than owed
    try:
        form_once.take(conn, form_once.of(form), now)    # a double press of a part of the sum: the key of the form
        return _pay(conn, login, month, raw, form, now, author, today)
    except Exception:
        conn.rollback()
        raise


def _pay(conn, login: str, month: str, raw: str, form, now: str, author: str, today: str) -> float:
    t = totals(conn, login)
    row = next((m for m in t["months"] if m["month"] == month), None)
    owed = min(row["owed"] if row else 0, t["owed"])           # a month paid above its bonus (a sale reversed later) is set off
    if not raw:
        amount = owed
    elif _NUMBER.match(raw):
        amount = round(float(raw.replace(",", ".")), 2)
    else:
        raise ReferralError("Сумма: число рублей.", "amount")
    if amount <= CENT:
        raise ReferralError("За этот месяц выплачивать нечего.", "amount")
    if amount > owed + CENT:
        raise ReferralError("Больше, чем к выплате (за месяц и с учётом прежних переплат): %s ₽." % owed, "amount")
    from . import b2b_money                                     # the audit 2026-12-14 (as #282): not after today (Moscow), not before ДДС
    try:
        day = b2b_money._day(form.get("day"), today or now)
    except b2b_money.MoneyError as err:
        raise ReferralError(str(err), "day")
    start = b2b_money.dds_from(conn)                            # the payouts are not in ДДС themselves: only the same first day of the count
    if start and start <= (today or now)[:10] and day < start:
        raise ReferralError("Дата не может быть раньше %s — дня, с которого панель ведёт учёт денег (ДДС)." % b2b_money._ru(start), "day")
    comment = " ".join(str(form.get("comment") or "").split())[:300]
    conn.execute("INSERT INTO b2b_referral_paid (login, month, amount, day, comment, at, author) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (login, month, amount, day, comment, now, author))
    store.write_audit(conn, now, author, "b2b_referral_paid", {"login": login, "month": month, "amount": amount, "day": day, "comment": comment})
    return amount


def undo_pay(conn, login: str, paid_id, reason, now: str, author: str) -> None:
    login = users.normalize(login)
    reason = _text(reason, "reason")
    if not reason:
        raise ReferralError("Напишите причину: она попадёт в журнал.", "reason")
    row = conn.execute("SELECT id, month, amount FROM b2b_referral_paid WHERE id = ? AND login = ? AND undone_at = ''",
                       (int(paid_id), login)).fetchone()
    if row is None:
        raise ReferralError("Такой выплаты нет или она уже отменена.")
    conn.execute("UPDATE b2b_referral_paid SET undone_at = ?, undone_by = ? WHERE id = ?", (now, author, row[0]))
    store.write_audit(conn, now, author, "b2b_referral_paid_undo", {"login": login, "month": row[1], "amount": row[2], "reason": reason})


def payouts(conn, login: str, limit: int = 100) -> List[dict]:
    rows = conn.execute("SELECT id, month, amount, day, comment, at, author, undone_at, undone_by FROM b2b_referral_paid WHERE login = ? "
                        "ORDER BY id DESC LIMIT ?", (users.normalize(login), limit)).fetchall()
    return [dict(zip(("id", "month", "amount", "day", "comment", "at", "author", "undone_at", "undone_by"), r)) for r in rows]


def partners(conn) -> List[dict]:
    """Every partner with «Передаёт» or with a handoff: its totals (the office's table)."""
    s = settings(conn)
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    logins = {r[0] for r in conn.execute("SELECT login FROM b2b_program_client WHERE hands = 1")}
    logins |= {r[0] for r in conn.execute("SELECT DISTINCT login FROM b2b_referral")}
    out = []
    for login in sorted(logins, key=lambda x: names.get(x, x).casefold()):
        t = totals(conn, login, s)
        out.append(dict(t, login=login, name=names.get(login, login), new=conn.execute(
            "SELECT COUNT(*) FROM b2b_referral WHERE login = ? AND status = 'new'", (login,)).fetchone()[0]))
    return out
