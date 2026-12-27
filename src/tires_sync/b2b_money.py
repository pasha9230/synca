"""«Продажи → B2B»: the money of a B2B client (the owner 2026-12-08, answer 3): the payment of each order of its catalog, its balance (an
advance the administrator credits), its debt and its limit.

- An order of the client's catalog (shop_order) has a payment: «Не оплачен» / «Оплачен частично» / «Оплачен» by the sum paid against the
  sum of the order (the client's prices as they are now). The office records a payment: from the balance or paid apart (cash, a transfer).
- The balance: the advances the administrator credits minus what is returned and what paid orders. Crediting an advance pays the client's
  sold orders from it at once, the oldest first; the hourly tick does the same for the orders sold later (settle).
- The debt = the unpaid part of the sold orders («Выполнено» / «Отправлен в ТК») minus the balance, never below 0.
- The limit of a client: by its level of «B2B → Программы» (a client without «Продаёт» — the first level), or set by hand. When the limit
  is switched on, a new order of the catalog is refused while the unpaid part of the client's live orders (sold and in work) minus the
  balance reaches the limit, or the order would go over what is left of it.
- Only the orders created from the day «Считать с» (by default the day this came to the panel): the orders of before are not debts.

«Финансы → ДДС» (the owner 2026-12-09): the money of a B2B order counted here comes into ДДС on the day the office marked it, into the
wallet chosen then (an advance, a payment apart; a return to the client goes out of its wallet) — dds_rows; ДДС does not count such an
order's sale as cash any more (counted_orders), so nothing is counted twice. A payment from the balance moves no money. An overpaid order
(cancelled, deleted, cheaper) gives its money back to the balance by itself (_settle). Merged orders: the debt and the payments go to the
order they were merged into. Every change goes to the journal of the client; the administrator changes, the partner
looks."""
from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Tuple

from . import form_once, store, users

SETTINGS_KEY = "b2b_credit"
SINCE_KEY = "b2b_credit_since"           # app_state: the first day counted, written once by the migration (the day of the release)
# the owner 2026-12-08: the limits by the level (settings); the limit itself is off until the administrator switches it on
DEFAULTS = {"on": False, "limits": {"start": 120000, "partner": 200000, "key": 300000, "flagman": 450000}}
LIMIT_MAX = 100_000_000
AMOUNT_MAX = 100_000_000
COMMENT_MAX = 300
SOLD = ("done", "shipped")                                   # «Выполнено», «Отправлен в ТК» (the roles of the stages)
CANCELLED = ("cancel", "oth", "return_agree", "return_given", "return")
KINDS = {"deposit": "Зачислен аванс", "withdraw": "Списано с баланса", "balance_pay": "Оплата с баланса", "pay": "Оплата заказа",
         "refund": "Переплата возвращена на баланс", "bonus_pay": "Оплата бонусом KPI"}
PAY_WORDS = {"unpaid": "Не оплачен", "partial": "Оплачен частично", "paid": "Оплачен"}
REFUSE = "Оплатите заказы, чтобы сбросить лимит и продолжить работу"
CENT = 0.005
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^\d{1,9}(?:[.,]\d{1,2})?$")


class MoneyError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


def _round(value: float) -> float:
    return round(float(value) + 0.0, 2)


def _amount(value, field: str = "amount") -> float:
    raw = str(value or "").strip().replace(" ", "").replace(" ", "")
    if not _NUMBER.match(raw):
        raise MoneyError("Сумма: число рублей больше 0, например 15000 или 15000,50.", field)
    amount = float(raw.replace(",", "."))
    if not 0 < amount <= AMOUNT_MAX:
        raise MoneyError("Сумма: больше 0 и не больше %s ₽." % "{:,}".format(AMOUNT_MAX).replace(",", " "), field)
    return _round(amount)


def dds_from(conn) -> str:
    """The first day of «Финансы → ДДС» («Считать с» of its settings): a payment dated before it never reaches ДДС (dds_rows)."""
    from . import finance_dds
    return str(finance_dds.settings(conn).get("auto_from") or "")


def _ru(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4])


def _day(value, today: str, conn=None) -> str:
    """The day of a payment, an advance or a return (the audit 2026-12-14): not after today (Moscow) — a future day would land in a future
    period — and, when the money goes to ДДС (`conn` given) and ДДС has begun, not before its first day, else it would vanish from ДДС. Old rows
    are never touched: only what is written now is checked."""
    today = today[:10]
    day = str(value or "").strip() or today
    if not _DAY.match(day):
        raise MoneyError("Дата: ГГГГ-ММ-ДД.", "day")
    if day > today:
        raise MoneyError("Дата не может быть позже сегодняшней (%s): деньги записываются днём, когда пришли или ушли." % _ru(today), "day")
    start = dds_from(conn) if conn is not None else ""
    if start and start <= today and day < start:            # ДДС not started yet: its opening balances hold what came before
        raise MoneyError("Дата не может быть раньше %s: с этого дня ведётся ДДС, более ранняя оплата в ДДС не попадёт. "
                         "Поставьте дату с %s или поменяйте начало учёта в «Финансы → ДДС → Остатки и настройки»." % (_ru(start), _ru(start)), "day")
    if conn is not None:                                        # a closed period never changes (as every row of ДДС, finance.check_open)
        _check_open(conn, day, "запись денег клиента", today)
    return day


def _check_open(conn, day: str, what: str, today: str = "") -> None:
    """A payment, an advance or a return of the client dated in a closed period («Раздел прибыли → Закрыть период») is refused: it would
    change the closed ДДС. The first open day is named."""
    from . import finance
    text = finance.closed_text(conn, day, what, today[:10] or None, "Поставьте дату в открытом периоде.")
    if text:
        raise MoneyError(text, "day")


def _comment(value) -> str:
    return " ".join(str(value or "").split())[:COMMENT_MAX]


# ---- the settings -----------------------------------------------------------------------------------------------------------------
# 2026-12-25 (the owner: «любой параметр — с „Действует с“, историей и отменой»): the limits of the levels are versions with «Действует с»,
# an author and a time, a history «было → стало» and «Отменить» (as the levels of «Программы», b2b_program). The switch «on» and «Считать
# с» act at once (not versioned). The limits saved before are the first version «действует всегда» (from ""): the same sums as before.
# The client's limit on a day = the version in force that day.

LIMITS_KEY = "b2b_credit.limits_versions"
SEED_BY = "начальные настройки"


def _saved(conn) -> dict:
    try:
        saved = json.loads(store.get_state(conn, SETTINGS_KEY) or "{}")
    except ValueError:
        saved = {}
    return saved if isinstance(saved, dict) else {}


def _legacy_limits(saved: dict) -> Dict[str, int]:
    out = dict(DEFAULTS["limits"])
    if isinstance(saved.get("limits"), dict):            # the first four levels and any level added in «B2B → Программы» (2026-12-25)
        for code, value in saved["limits"].items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[code] = int(value)
    return out


def limit_versions(conn) -> List[dict]:
    """Every version of the limits (the undone ones too), by id. None saved: one version «действует всегда» of the value saved before."""
    try:
        got = json.loads(store.get_state(conn, LIMITS_KEY) or "null")
    except ValueError:
        got = None
    if isinstance(got, dict) and isinstance(got.get("versions"), list):
        out = [v for v in got["versions"] if isinstance(v, dict) and isinstance(v.get("limits"), dict)]
        if out:
            return sorted(out, key=lambda v: int(v.get("id") or 0))
    return [{"id": 1, "from": "", "at": "", "by": SEED_BY, "undone": "", "limits": _legacy_limits(_saved(conn))}]


def _live(vs: List[dict]) -> List[dict]:
    return sorted((v for v in vs if not v.get("undone")), key=lambda v: (str(v.get("from") or ""), int(v.get("id") or 0)))


def limits_on(conn, day: str, vs: Optional[List[dict]] = None) -> dict:
    """The version of the limits in force on `day` (the latest «Действует с» not after it; the same day — the one saved later)."""
    live = _live(vs if vs is not None else limit_versions(conn))
    found = [v for v in live if str(v.get("from") or "") <= day]
    return found[-1] if found else live[0]


def latest_limits(conn, vs: Optional[List[dict]] = None) -> dict:
    return _live(vs if vs is not None else limit_versions(conn))[-1]


def _today() -> str:
    from . import b2b_program
    return b2b_program._today()


def settings(conn, day: Optional[str] = None) -> dict:
    """The switch, «Считать с» and the limits of the levels in force on `day` (today by default)."""
    saved = _saved(conn)
    out = {"on": bool(saved.get("on", DEFAULTS["on"])),
           "limits": {k: int(v) for k, v in limits_on(conn, str(day or _today())[:10])["limits"].items()}}
    out["since"] = store.get_state(conn, SINCE_KEY) or ""
    return out


def _from_day(form, today: str, base: dict) -> str:
    """«Действует с» of a form (field «limits_from», else «valid_from» of «Программы»): not before today, not before a planned version.
    The field absent — «действует всегда» (from "")."""
    value = form.get("limits_from") if "limits_from" in form else form.get("valid_from") if "valid_from" in form else None
    if value is None:
        day = ""
    else:
        day = str(value).strip()
        if not _DAY.match(day):
            raise MoneyError("Лимит долга, «Действует с»: укажите дату.", "limits_from")
        if day < today:
            raise MoneyError("Лимит долга, «Действует с»: не раньше сегодняшнего дня.", "limits_from")
    if str(base.get("from") or "") > day:
        raise MoneyError("Лимиты уже запланированы с %s: новые — не раньше этой даты (или сначала отмените запланированные)."
                         % _ru(base["from"]), "limits_from")
    return day


def _ru(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(str(day or "")) == 10 else "всегда"


def set_on(conn, on: bool, now: str, author: str) -> bool:
    """The switch of the limit alone («Модули»): the versions of the limits and «Считать с» are not touched. Journal. False: no change."""
    was = settings(conn)
    if bool(on) == was["on"]:
        return False
    store.set_state(conn, SETTINGS_KEY, json.dumps(dict(_saved(conn), on=bool(on))))
    store.write_audit(conn, now, author, "b2b_credit_settings", {"was": was, "now": dict(was, on=bool(on)), "names": _names(conn)})
    return True


def _names(conn) -> Dict[str, str]:
    """The names of the levels by code (any version: a removed or a new level is named as in «Программы»)."""
    from . import b2b_program
    out = {}
    for v in b2b_program.versions(conn):
        for t in v["tiers"]:
            out[t["code"]] = t["name"]
    return out


def _add_version(conn, limits: Dict[str, int], day: str, now: str, author: str, levels_id: Optional[int] = None) -> dict:
    vs = limit_versions(conn)
    base = latest_limits(conn, vs)
    version = {"id": max(int(v.get("id") or 0) for v in vs) + 1, "from": day, "at": now, "by": author, "undone": "", "limits": limits}
    if levels_id:
        version["levels_id"] = int(levels_id)          # saved with that version of the levels («Программы»): undone with it
    store.set_state(conn, LIMITS_KEY, json.dumps({"versions": vs + [version]}, ensure_ascii=False))   # the old value: the first version
    return base


def save_settings(conn, form, now: str, author: str, today: Optional[str] = None) -> bool:
    """«Лимит долга»: on/off and «Считать с» (at once); the limit of each level — a new version «Действует с» (field «limits_from») when a
    sum differs from the latest version. The journal: b2b_credit_settings. False: nothing changed."""
    from . import b2b_program
    today = str(today or now)[:10]
    base = latest_limits(conn)
    was = settings(conn, today)
    shown = [t["code"] for t in b2b_program.all_tiers(conn)]
    limits = {k: v for k, v in base["limits"].items() if k not in shown}       # a removed level keeps its sum
    for code in shown:
        raw = str(form.get("limit_" + code) or "").strip().replace(" ", "")
        if not raw and code not in DEFAULTS["limits"]:      # a level added later: empty — the limit of the nearest level below
            continue
        if not raw.isdigit() or not 0 <= int(raw) <= LIMIT_MAX:
            raise MoneyError("Лимит уровня: целое число рублей от 0.", "limit_" + code)
        limits[code] = int(raw)
    since = str(form.get("since") or "").strip() or was["since"]
    if since and not _DAY.match(since):
        raise MoneyError("«Считать с»: дата ГГГГ-ММ-ДД.", "since")
    on = form.get("on") == "1"
    changed_limits = limits != base["limits"]
    if not changed_limits and on == was["on"] and since == was["since"]:
        return False
    day = _from_day(form, today, base) if changed_limits else None
    if changed_limits:
        _add_version(conn, limits, day, now, author)
    store.set_state(conn, SETTINGS_KEY, json.dumps(dict(_saved(conn), on=on)))
    store.set_state(conn, SINCE_KEY, since)
    names = {t["code"]: t["name"] for t in b2b_program.all_tiers(conn)}
    store.write_audit(conn, now, author, "b2b_credit_settings",
                      {"was": dict(was, limits=base["limits"]), "now": {"on": on, "limits": limits, "since": since}, "names": names, "from": day})
    return True


def level_limits_typed(form, keys) -> Dict[str, Optional[int]]:
    """The fields «Лимит долга, ₽» of «B2B → Программы» (limit_<key>), checked before anything is saved: {key: sum or None (empty)}."""
    out: Dict[str, Optional[int]] = {}
    for key in keys:
        raw = str(form.get("limit_" + key) or "").strip().replace(" ", "").replace("\u00a0", "")
        if raw and (not raw.isdigit() or int(raw) > LIMIT_MAX):
            raise MoneyError("Лимит долга уровня: целое число рублей от 0.", "limit_" + key)
        out[key] = int(raw) if raw else None
    return out


def check_level_limits(conn, form, today: str, typed: Dict[str, Optional[int]]) -> None:
    """«Действует с» of the limits typed in «Программы», checked before the levels are saved (nothing half-saved): only when a sum would
    change or a level is added."""
    base = latest_limits(conn)["limits"]
    if not (str(form.get("name_new") or "").strip() or any(v is not None and base.get(k) != v for k, v in typed.items() if k != "new")):
        return
    if "valid_from" in form or "limits_from" in form:
        _from_day(form, today, latest_limits(conn))


def save_level_limits(conn, typed: Dict[str, Optional[int]], new_codes, now: str, author: str, form=None, today: Optional[str] = None,
                      levels_id: Optional[int] = None) -> bool:
    """The limits typed beside the levels in «B2B → Программы» (the owner 2026-12-25: «по дефолту они и так задаются в настройках»):
    a sum typed — the level's limit; a level just added with the field empty — the limit of the nearest level below, written as its own;
    an old level left empty keeps what it had. A new version from the form's «Уровни действуют с». False: nothing changed."""
    from . import b2b_program
    today = str(today or now)[:10]
    base = latest_limits(conn)
    limits = dict(base["limits"])
    tiers = b2b_program.all_tiers(conn)
    cur = dict(settings(conn), limits=base["limits"])
    for t in tiers:
        code = t["code"]
        value = typed.get("new" if code in new_codes else code)
        if value is not None:
            limits[code] = value
        elif code in new_codes:
            limits[code] = level_limit(conn, code, cur, tiers)["sum"]
    if limits == base["limits"]:
        return False
    day = _from_day(form or {}, today, base)
    _add_version(conn, limits, day, now, author, levels_id)
    s = settings(conn)
    store.write_audit(conn, now, author, "b2b_credit_settings", {"was": dict(s, limits=base["limits"]), "now": dict(s, limits=limits),
                                                                 "names": {t["code"]: t["name"] for t in tiers}, "from": day})
    return True


def limits_undoable(conn, today: str, vs: Optional[List[dict]] = None) -> Optional[dict]:
    """The version «Отменить» acts on: the last saved one (live) not in force yet or in force from today; never the only one."""
    vs = vs if vs is not None else limit_versions(conn)
    live = [v for v in vs if not v.get("undone")]
    if len(live) < 2:
        return None
    last = max(live, key=lambda v: int(v.get("id") or 0))
    return last if str(last.get("from") or "") >= today else None


def undo_limits(conn, version_id, now: str, author: str, today: Optional[str] = None) -> dict:
    """«Отменить» the last version of the limits: marked undone (kept in the history); the version before it acts again. Journal."""
    today = str(today or now)[:10]
    vs = limit_versions(conn)
    found = limits_undoable(conn, today, vs)
    if found is None or str(found["id"]) != str(version_id):
        raise MoneyError("Отменить можно только последнюю версию лимитов, которая ещё не вступила в силу или вступила сегодня.", "undo")
    found["undone"], found["undone_by"] = now, author
    store.set_state(conn, LIMITS_KEY, json.dumps({"versions": vs}, ensure_ascii=False))
    after = limits_on(conn, today, vs)
    store.write_audit(conn, now, author, "b2b_credit_limits_undo", {"id": found["id"], "from": found.get("from") or "",
                                                                   "was": found["limits"], "now": after["limits"], "names": _names(conn)})
    return found


def linked_limits(conn, levels_id, today: str) -> Optional[dict]:
    """The version of the limits saved together with the version `levels_id` of the levels, when «Отменить» can still undo it."""
    found = limits_undoable(conn, today)
    return found if found is not None and int(found.get("levels_id") or 0) == int(levels_id) else None


def undo_with_levels(conn, levels_id, now: str, author: str, today: str) -> Optional[dict]:
    """«Отменить» a version of the levels: the limits saved with it in «Программы» are undone with it (when still undoable)."""
    found = linked_limits(conn, levels_id, today)
    return undo_limits(conn, found["id"], now, author, today) if found else None


def _limits_diff(conn, was: Optional[dict], now: dict) -> List[str]:
    from . import b2b_program
    name = lambda c: b2b_program.tier_name(conn, c)     # noqa: E731
    if was is None:
        return ["начальные лимиты: " + "; ".join("%s %s ₽" % (name(c), "{:,}".format(int(v)).replace(",", " ")) for c, v in now.items())]
    out = []
    for c, v in now.items():
        if c not in was:
            out.append("«%s»: %s ₽" % (name(c), "{:,}".format(int(v)).replace(",", " ")))
        elif int(was[c]) != int(v):
            out.append("«%s»: %s → %s ₽" % (name(c), "{:,}".format(int(was[c])).replace(",", " "), "{:,}".format(int(v)).replace(",", " ")))
    return out or ["без изменений"]


def limits_history(conn, today: Optional[str] = None) -> dict:
    """«История лимитов долга»: the versions, newest first, with the state, «было → стало» and whether «Отменить» acts on it."""
    today = str(today or _today())[:10]
    vs = limit_versions(conn)
    current = limits_on(conn, today, vs)
    undo = limits_undoable(conn, today, vs)
    rows = []
    for v in sorted(vs, key=lambda v: int(v.get("id") or 0), reverse=True):
        before = [x for x in _live([x for x in vs if int(x.get("id") or 0) < int(v.get("id") or 0)])
                  if str(x.get("from") or "") <= str(v.get("from") or "")]
        prev = before[-1] if before else None
        state = ("undone" if v.get("undone") else "future" if str(v.get("from") or "") > today else "current" if v is current else "old")
        rows.append(dict(v, state=state, changes=_limits_diff(conn, prev["limits"] if prev else None, v["limits"]), can_undo=undo is v,
                         back=_limits_diff(conn, v["limits"], prev["limits"]) if prev else []))
    latest = latest_limits(conn, vs)
    return {"rows": rows, "current": current, "latest": latest, "planned": latest is not current}


def manual_history(conn, login: str, limit: int = 20) -> List[dict]:
    """«История ручного лимита» of a client: the journal b2b_credit_limit (when, who, было → стало), newest first."""
    login = users.normalize(login)
    out = []
    for at, author, detail in conn.execute("SELECT at, author, detail FROM audit WHERE action = 'b2b_credit_limit' AND detail LIKE ? "
                                           "ORDER BY id DESC LIMIT ?", ('%' + json.dumps(login, ensure_ascii=False) + '%', limit * 3)):
        try:
            d = json.loads(detail)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("login") == login:
            out.append({"at": at, "by": author, "was": d.get("was"), "now": d.get("now")})
    return out[:limit]


# ---- the orders and their payments --------------------------------------------------------------------------------------------------

def _state(role: str, kind: str) -> str:
    """«sold» (Выполнено / Отправлен в ТК), «cancelled» (Отмена, ОТХ, возврат; a stage of the owner closed or lost), else «open»."""
    if role in SOLD:
        return "sold"
    if role in CANCELLED or (not role and kind in ("lost", "closed")):
        return "cancelled"
    return "open"


def pay_status(total: float, paid: float) -> str:
    if paid <= CENT:
        return "unpaid"
    return "paid" if paid + CENT >= total else "partial"


def _paid_by_order(conn, login: str) -> Dict[int, float]:
    """Order → paid: its payments minus what of them went back to the balance («refund» of an overpayment)."""
    return {int(r[0]): float(r[1]) for r in conn.execute(
        "SELECT order_id, SUM(CASE kind WHEN 'refund' THEN -amount ELSE amount END) FROM b2b_money WHERE login = ? "
        "AND kind IN ('pay', 'balance_pay', 'bonus_pay', 'refund') AND undone_at = '' AND order_id IS NOT NULL GROUP BY order_id", (login,))}


def _begin(conn) -> None:
    """The check and the write under one write lock (a second press, two tabs, the hourly tick meanwhile: never paid twice)."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")


def _locked(work):
    """Runs `work()` in a write transaction: committed on success, rolled back on any error."""
    def run(conn, *args, **kwargs):
        _begin(conn)
        try:
            got = work(conn, *args, **kwargs)
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        return got
    run.__doc__ = work.__doc__
    return run


def _targets(conn) -> Dict[int, int]:
    """An order merged into another → the order it lives in now (finance_dds._sources: the one rule of the merges)."""
    from .finance_dds import _sources
    return _sources(conn)


def _groups(conn, login: str, since: str, targets: Dict[int, int]) -> Dict[int, dict]:
    """The order a client's catalog orders live in now → {"created": the earliest, "ids": the client's orders in it}."""
    out: Dict[int, dict] = {}
    for order_id, created in conn.execute("SELECT order_id, created_at FROM shop_order WHERE login = ? AND substr(created_at, 1, 10) >= ?",
                                          (login, since)):
        target = targets.get(int(order_id), int(order_id))
        got = out.setdefault(target, {"created": created, "ids": []})
        got["created"] = min(got["created"], created)
        got["ids"].append(int(order_id))
    # an order the client's money was written to (a merged order, then «Разъединить»): it stays a row, its money never vanishes
    for order_id, at in conn.execute("SELECT order_id, MIN(at) FROM b2b_money WHERE login = ? AND order_id IS NOT NULL AND undone_at = '' "
                                     "GROUP BY order_id", (login,)):
        target = targets.get(int(order_id), int(order_id))
        if target not in out:
            out[target] = {"created": at, "ids": [int(order_id)], "money_only": True}
    return out


def _outside(conn, ids: List[int], total: float, cancelled: bool) -> float:
    """What the orders were paid outside this page, the way ДДС counts it by itself (finance_dds.wanted): the transfers of «Получено на
    карту» tied to them in full, and the «Предоплата» of their cards not covered by them, up to the sum — only for an order not cancelled
    (ДДС takes a prepayment with the sale only)."""
    if not ids:
        return 0.0
    marks = ",".join("?" * len(ids))
    receipts = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM finance_card_receipt WHERE deleted_at = '' AND order_id IN (%s)"
                                  % marks, ids).fetchone()[0] or 0)
    if cancelled:
        return _round(receipts)
    prepay = float(conn.execute("SELECT COALESCE(SUM(prepay_amount), 0) FROM order_card WHERE prepay = 1 AND id IN (%s) AND id NOT IN "
                                "(SELECT order_id FROM order_prepay WHERE way = 'balance')" % marks, ids).fetchone()[0] or 0)
    # «С баланса B2B-клиента» (order_prepay, 2026-12-12): the card's sum is that payment from the balance, counted in b2b_money already
    return _round(receipts + max(0.0, min(prepay, float(total)) - receipts))


def orders(conn, login: str, all_days: bool = False) -> List[dict]:
    """The client's orders of the catalog counted here (created from «Считать с»; `all_days`: every one), the newest first: id, date,
    status for the office, state (sold / open / cancelled), sum, pieces, paid, due (what is left to pay; 0 for a cancelled one), the
    payment status, overpaid (paid above the sum; for a cancelled or deleted order — all it paid: «Вернуть на баланс»). A deleted
    order stays here as cancelled while it has money (its payments never vanish)."""
    login = users.normalize(login)
    since = "" if all_days else settings(conn)["since"]
    paid = _paid_by_order(conn, login)
    groups = _groups(conn, login, since, _targets(conn))
    out = []
    for order_id in sorted(groups, reverse=True):              # merged orders: one row, the order they live in now
        stage, role, kind, total, pieces, card = conn.execute(
            "SELECT COALESCE(s.name, ''), COALESCE(s.role, ''), COALESCE(s.kind, ''), "
            "(SELECT COALESCE(SUM(i.qty * i.sale_unit), 0) FROM order_item i WHERE i.order_id = x.oid), "
            "(SELECT COALESCE(SUM(i.qty), 0) FROM order_item i WHERE i.order_id = x.oid), c.id "
            "FROM (SELECT ? AS oid) x LEFT JOIN order_card c ON c.id = x.oid LEFT JOIN order_stage s ON s.id = c.stage_id",
            (order_id,)).fetchone()
        ids = sorted(set(groups[order_id]["ids"]) | {order_id})
        created = groups[order_id]["created"]
        money_only = bool(groups[order_id].get("money_only"))  # not the client's order now: only the client's own money here
        early_state = "cancelled" if card is None or money_only else _state(role, kind)
        outside = 0.0 if money_only else _outside(conn, ids, total, early_state == "cancelled")
        got = _round(sum(paid.get(i, 0.0) for i in ids) + outside)
        if card is None and abs(got) <= CENT:                 # a deleted order with no money: not here
            continue
        state = "cancelled" if card is None or groups[order_id].get("money_only") else _state(role, kind)   # not the client's now: all back
        total = _round(total)
        due = 0.0 if state == "cancelled" else max(0.0, _round(total - got))
        over = max(0.0, _round(got - (0.0 if state == "cancelled" else total)))
        status = pay_status(total, got)
        out.append({"id": int(order_id), "created_at": created, "stage": stage if card is not None else "Удалён", "state": state,
                    "total": total, "pieces": int(pieces), "paid": got, "due": due, "over": over, "pay": status, "pay_word": PAY_WORDS[status],
                    "ids": ids, "merged": [i for i in ids if i != order_id], "outside": outside})
    return out


def _order_of(conn, login: str, order_id, all_days: bool = False) -> Optional[dict]:
    """The row of orders() an order id belongs to (the order itself or one merged into it)."""
    target = _targets(conn).get(int(order_id), int(order_id))
    return next((o for o in orders(conn, login, all_days) if o["id"] == target), None)


def order_pay(conn, order_id) -> Optional[dict]:
    """The payment of one order of a catalog (the order's card, the client's «Мои заказы»): None — not an order of a client's catalog
    or created before «Считать с»."""
    order_id = int(order_id)
    targets = _targets(conn)
    ids = [order_id] + [s for s, t in targets.items() if t == order_id]
    row = conn.execute("SELECT login FROM shop_order WHERE order_id IN (%s) LIMIT 1" % ",".join("?" * len(ids)), ids).fetchone()
    if row is None:
        return None
    return _order_of(conn, row[0], order_id)


def pay_words(conn, login: str) -> Dict[int, str]:
    """Order → its payment in words, for the client's list of orders (orders before «Считать с»: none)."""
    return {i: o["pay_word"] for o in orders(conn, login) if o["state"] != "cancelled" for i in o["ids"]}


# ---- «Ждут оплаты»: the easy mark of a payment (the owner 2026-12-10) --------------------------------------------------------------

def waiting(conn, login: str = "") -> List[dict]:
    """The sold orders (Выполнено / Отправлен в ТК) not paid in full, of one client or of all, the oldest first: the rows of orders() with
    the client's login and name. What «Оплачено» pays (mark_paid → pay): the same money as «Оплаты» of the card, never twice."""
    logins = [users.normalize(login)] if login else [r[0] for r in conn.execute("SELECT DISTINCT login FROM shop_order ORDER BY login")]
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    out = []
    for who in logins:
        for o in orders(conn, who):
            if o["state"] == "sold" and o["due"] > CENT:
                out.append(dict(o, login=who, name=names.get(who, who)))
    return sorted(out, key=lambda r: (r["created_at"], r["id"]))


def login_of_order(conn, order_id) -> str:
    """The client whose catalog order it is (an order merged into another: the client of either); "" — not a client's order."""
    order_id = int(order_id)
    ids = [order_id] + [s for s, t in _targets(conn).items() if t == order_id]
    row = conn.execute("SELECT login FROM shop_order WHERE order_id IN (%s) LIMIT 1" % ",".join("?" * len(ids)), ids).fetchone()
    return row[0] if row else ""


def mark_paid(conn, order_ids, amounts: Dict[int, str], wallet, now: str, author: str, today: str = "", once: str = "") -> dict:
    """«Оплачено» of one row or «Отметить выбранные оплаченными» (the owner 2026-12-10): each order is a payment «paid apart» (pay, the
    kind «pay») of the sum typed for it — by default all that is left — into `wallet` (empty: the wallet of the settings), dated today.
    An order already paid, cancelled or not a client's is told and skipped; the others are paid. `once`: the
    key of the form (form_once), an order this very form paid already is only counted. {paid: [(id, sum)], failed: [(id, text)], repeated}."""
    paid, failed, repeated = [], [], 0
    for order_id in dict.fromkeys(int(i) for i in order_ids):
        who = login_of_order(conn, order_id)
        if not who:
            failed.append((order_id, "не заказ клиента"))
            continue
        row = _order_of(conn, who, order_id)
        if row is not None and row["state"] == "open":          # «Ждут оплаты» are the sold ones; a prepayment — «Оплаты» of the card
            failed.append((order_id, "заказ ещё не выполнен — предоплата вносится в «Оплатах» карточки клиента"))
            continue
        try:
            sent = {"amount": str(amounts.get(order_id, "") or "").strip(), "source": "manual", "wallet": wallet}
            key = form_once.of(dict(sent, **{form_once.FIELD: form_once.part(once, order_id)}))      # without the day: a repeat after midnight is the same
            got = pay(conn, who, order_id, dict(sent, day=today), now, author, today, once=key)
        except form_once.Repeated as err:
            if err.changed:                                     # «Назад» and another sum: told as not written, never as written
                failed.append((order_id, str(err)))
            else:
                repeated += 1
            continue
        except MoneyError as err:
            failed.append((order_id, str(err)))
            continue
        paid.append((order_id, got))
    return {"paid": paid, "failed": failed, "repeated": repeated}


# ---- the balance, the debt, the limit -------------------------------------------------------------------------------------------

def balance(conn, login: str) -> float:
    row = conn.execute("SELECT COALESCE(SUM(CASE WHEN kind IN ('deposit', 'refund') THEN amount ELSE -amount END), 0) FROM b2b_money "
                       "WHERE login = ? AND kind IN ('deposit', 'withdraw', 'balance_pay', 'refund') AND undone_at = ''",
                       (users.normalize(login),)).fetchone()
    return _round(row[0])


def level_of(conn, login: str, month: str) -> str:
    """The level the limit is taken by: the client's level of «B2B → Программы» this month when it «Продаёт», else the first level."""
    from . import b2b_program
    if b2b_program.models(conn, login)["sells"]:
        return b2b_program.tier_of(conn, login, month)["code"]
    return b2b_program.settings(conn)["tiers"][0]["code"]     # the lowest level (never removed)


def manual_limit(conn, login: str) -> Optional[int]:
    row = conn.execute("SELECT limit_manual FROM b2b_credit WHERE login = ?", (users.normalize(login),)).fetchone()
    return None if row is None or row[0] is None else int(row[0])


def limit_of(conn, login: str, month: str, s: Optional[dict] = None) -> dict:
    """{"sum", "manual", "level"}: the limit set by hand, else the level's one."""
    s = s or settings(conn)
    hand = manual_limit(conn, login)
    level = level_of(conn, login, month)
    return {"sum": hand if hand is not None else level_limit(conn, level, s)["sum"], "manual": hand is not None, "level": level}


def level_limit(conn, code: str, s: Optional[dict] = None, tiers: Optional[List[dict]] = None) -> dict:
    """{"sum", "own", "from_code", "from_name"} of a level: its own sum, else (a level added with no sum) the sum of the nearest level below
    it with one (the owner 2026-12-25: «пустой лимит = лимит ближайшего нижнего уровня»). A level unknown now: the lowest level's sum."""
    from . import b2b_program
    s = s or settings(conn)
    tiers = tiers if tiers is not None else b2b_program.all_tiers(conn)
    if code in s["limits"]:
        return {"sum": int(s["limits"][code]), "own": True, "from_code": code, "from_name": ""}
    order = [t["code"] for t in tiers]
    i = order.index(code) if code in order else 0
    for t in reversed(tiers[:i + 1]):
        if t["code"] in s["limits"]:
            return {"sum": int(s["limits"][t["code"]]), "own": False, "from_code": t["code"], "from_name": t["name"]}
    return {"sum": 0, "own": False, "from_code": "", "from_name": ""}


def limit_rows(conn, s: Optional[dict] = None, latest: bool = False) -> List[dict]:
    """«Лимит долга» by the levels: a row of every level of the settings (today's and the planned ones), its own sum or the one it takes.
    `latest`: the sums of the latest version (the forms edit it; a planned one if any)."""
    from . import b2b_program
    s = s or settings(conn)
    if latest:
        s = dict(s, limits=latest_limits(conn)["limits"])
    tiers = b2b_program.all_tiers(conn)
    return [dict(level_limit(conn, t["code"], s, tiers), code=t["code"], name=t["name"]) for t in tiers]


def summary(conn, login: str, month: str, s: Optional[dict] = None, rows: Optional[List[dict]] = None) -> dict:
    """The client's money now: balance, debt (sold unpaid − balance, ≥ 0), unpaid of the live orders, the limit and what is left of it."""
    s = s or settings(conn)
    rows = orders(conn, login) if rows is None else rows
    bal = balance(conn, login)
    sold_due = _round(sum(o["due"] for o in rows if o["state"] == "sold"))
    live_due = _round(sum(o["due"] for o in rows if o["state"] != "cancelled"))
    lim = limit_of(conn, login, month, s)
    used = max(0.0, _round(live_due - bal))
    over = _round(sum(o["over"] for o in rows))
    return {"balance": bal, "debt": max(0.0, _round(sold_due - bal)), "sold_due": sold_due, "unpaid": live_due, "used": used, "over": over,
            "limit": lim["sum"], "limit_manual": lim["manual"], "level": lim["level"], "left": max(0.0, _round(lim["sum"] - used)),
            "on": s["on"]}


def refusal(conn, login: str, amount: float, month: str) -> Optional[dict]:
    """Whether a new order of `amount` ₽ is refused by the limit (switched on): {"text", "debt", "unpaid", "limit", "left"} or None."""
    s = settings(conn)
    if not s["on"]:
        return None
    sm = summary(conn, login, month, s)
    if sm["used"] + CENT >= sm["limit"] or sm["used"] + float(amount) > sm["limit"] + CENT:
        return {"text": REFUSE, "debt": sm["debt"], "unpaid": sm["used"], "limit": sm["limit"], "left": sm["left"]}
    return None


# ---- the office's changes -------------------------------------------------------------------------------------------------------

def _add(conn, login: str, kind: str, amount: float, order_id, day: str, comment: str, now: str, author: str, wallet: str = "") -> int:
    cur = conn.execute("INSERT INTO b2b_money (login, kind, amount, order_id, day, comment, at, author, wallet) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (login, kind, amount, order_id, day, comment, now, author, wallet))
    return int(cur.lastrowid)


def wallets(conn) -> List[dict]:
    """The wallets a B2B client's money may come into (ДДС): a participant's own money, the points' cash, «Не указан»."""
    from . import finance_ledger as fl
    return [w for w in fl.wallets(conn) if not w["key"].startswith(fl.GIVEN) and w["key"] != fl.SUPPLIER] + [
        {"key": fl.NONE, "name": "Не указан (уточнить)"}]


def default_wallet(conn) -> str:
    from . import finance_dds
    return finance_dds.settings(conn)["prepay_wallet"]


def _wallet(conn, value) -> str:
    key = str(value or "").strip() or default_wallet(conn)
    if key not in {w["key"] for w in wallets(conn)}:
        raise MoneyError("Кошелёк: выберите из списка — куда пришли деньги.", "wallet")
    return key


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?, ?, ?, ?)",
                 (now, author, action, json.dumps(detail, ensure_ascii=False)))


@_locked
def deposit(conn, login: str, form, now: str, author: str, today: str = "") -> dict:
    """«Зачислить аванс» (the administrator): the balance grows; then the sold orders are paid from it, the oldest first.
    Returns {"id", "amount", "paid": [order ids]}."""
    form_once.take(conn, form_once.of(form), now)
    login = users.normalize(login)
    amount = _amount(form.get("amount"))
    day = _day(form.get("day"), today or now, conn)
    comment = _comment(form.get("comment"))
    wallet = _wallet(conn, form.get("wallet"))
    entry = _add(conn, login, "deposit", amount, None, day, comment, now, author, wallet)
    _audit(conn, now, author, "b2b_money", {"login": login, "kind": "deposit", "amount": amount, "day": day, "comment": comment,
                                            "wallet": wallet})
    paid = _settle(conn, login, now, author, today or now)
    return {"id": entry, "amount": amount, "paid": paid}


@_locked
def withdraw(conn, login: str, form, now: str, author: str, today: str = "") -> float:
    """«Вернуть / списать с баланса» (the administrator): the money of the balance given back or a correction; never below 0."""
    form_once.take(conn, form_once.of(form), now)
    login = users.normalize(login)
    amount = _amount(form.get("amount"))
    comment = _comment(form.get("comment"))
    if not comment:
        raise MoneyError("Напишите причину: она попадёт в журнал.", "comment")
    if amount > balance(conn, login) + CENT:
        raise MoneyError("На балансе меньше: %s ₽." % _rub(balance(conn, login)), "amount")
    day = _day(form.get("day"), today or now, conn)
    wallet = _wallet(conn, form.get("wallet"))
    _add(conn, login, "withdraw", amount, None, day, comment, now, author, wallet)
    _audit(conn, now, author, "b2b_money", {"login": login, "kind": "withdraw", "amount": amount, "day": day, "comment": comment,
                                            "wallet": wallet})
    return amount


@_locked
def pay(conn, login: str, order_id, form, now: str, author: str, today: str = "", once: str = "") -> float:
    """A payment of one order (the office): «from» balance or «manual» (paid apart: cash, a transfer); the sum by default — what is left
    to pay; never more than that, from the balance never more than the balance. `once`: the key with its own
    mark (mark_paid), else of the form. Returns the sum."""
    form_once.take(conn, once or form_once.of(form), now)
    login = users.normalize(login)
    order = _order_of(conn, login, order_id)
    if order is None:
        raise MoneyError("Такого заказа клиента нет (или он раньше даты «Считать с»).")
    order_id = order["id"]                                      # a merged order: paid in the order it lives in
    if order["state"] == "cancelled":
        raise MoneyError("Заказ отменён: оплата не нужна.")
    if order["due"] <= CENT:
        raise MoneyError("Заказ уже оплачен.")
    amount = _amount(form.get("amount")) if str(form.get("amount") or "").strip() else order["due"]
    if amount > order["due"] + CENT:
        raise MoneyError("Больше, чем осталось оплатить: %s ₽." % _rub(order["due"]), "amount")
    source = "balance_pay" if form.get("source") == "balance" else "pay"
    if source == "balance_pay" and amount > balance(conn, login) + CENT:
        raise MoneyError("На балансе меньше: %s ₽." % _rub(balance(conn, login)), "amount")
    day = _day(form.get("day"), today or now, conn if source == "pay" else None)   # from the balance: no money moves, no ДДС
    comment = _comment(form.get("comment"))
    wallet = _wallet(conn, form.get("wallet")) if source == "pay" else ""
    _add(conn, login, source, amount, int(order_id), day, comment, now, author, wallet)
    _audit(conn, now, author, "b2b_money", {"login": login, "kind": source, "amount": amount, "order": int(order_id), "day": day,
                                            "comment": comment, "wallet": wallet})
    return amount


@_locked
def undo(conn, login: str, entry_id, reason, now: str, author: str, bonus: bool = False) -> dict:
    """«Отменить» a payment or an advance (a mistake): it stops counting, the row stays with who undid it. An advance whose money
    already paid orders is refused while the balance would go below 0 (undo those payments first). A payment by the bonus of «Программы
    (KPI)» is undone only with its write-off (b2b_kpi.undo_writeoff, `bonus`): the bonus goes back to the bonus balance."""
    login = users.normalize(login)
    row = conn.execute("SELECT id, kind, amount, order_id, day FROM b2b_money WHERE id = ? AND login = ? AND undone_at = ''",
                       (int(entry_id), login)).fetchone()
    if row is None:
        raise MoneyError("Такой записи нет или она уже отменена.")
    if row[1] == "bonus_pay" and not bonus:
        raise MoneyError("Это оплата бонусом KPI: отмените её в карточке клиента → «Программа» → «Отменить списание», бонус вернётся.")
    if row[1] == "bonus_pay":                                   # the day of the write-off: a closed period never changes
        _check_open(conn, row[4], "отмена оплаты бонусом", now)
    if row[1] in DDS_ARTICLES and row[4] >= dds_from(conn):     # its row of ДДС (dds_rows) would vanish from a closed period
        _check_open(conn, row[4], "отмена записи денег клиента", now)
    reason = _comment(reason)
    if not reason:
        raise MoneyError("Напишите причину: она попадёт в журнал.", "reason")
    if row[1] in ("deposit", "refund") and float(row[2]) > balance(conn, login) + CENT:
        raise MoneyError("Эти деньги баланса уже оплатили заказы: сначала отмените те оплаты.")
    refunds: List[int] = []
    if row[1] in ("pay", "balance_pay", "bonus_pay") and row[3] is not None:
        group = _order_of(conn, login, row[3], all_days=True)
        ids = group["ids"] if group else [int(row[3])]
        paid = group["paid"] if group else _paid_by_order(conn, login).get(int(row[3]), 0.0)
        # «Отменить оплату» (2026-12-09): its money already went back to the balance («refund» — by hand or by the hourly step):
        # that return is undone with it, one operation; the hourly step then has nothing to give back again
        for rid, amount in conn.execute("SELECT id, amount FROM b2b_money WHERE login = ? AND kind = 'refund' AND undone_at = '' AND order_id IN (%s) "
                                        "ORDER BY id DESC" % ",".join("?" * len(ids)), [login] + list(ids)).fetchall():
            if paid - float(row[2]) >= -CENT:
                break
            refunds.append(int(rid))
            paid += float(amount)
        if paid - float(row[2]) < -CENT:
            raise MoneyError("Оплату по заказу №%d отменить нельзя: оплачено меньше, чем эта запись." % int(row[3]))
    marks = [row[0]] + refunds
    conn.execute("UPDATE b2b_money SET undone_at = ?, undone_by = ? WHERE id IN (%s)" % ",".join("?" * len(marks)), [now, author] + marks)
    if balance(conn, login) < -CENT:                            # the returned money already paid other orders: nothing is changed
        raise MoneyError("Деньги, вернувшиеся на баланс по этому заказу, уже оплатили другие заказы: сначала отмените те оплаты.")
    _audit(conn, now, author, "b2b_money_undo", {"login": login, "kind": row[1], "amount": row[2], "order": row[3], "reason": reason,
                                                 "refunds": len(refunds)})
    return {"kind": row[1], "amount": row[2], "order": row[3], "refunds": len(refunds)}


def settle(conn, login: str, now: str, author: str = "system", today: str = "") -> List[int]:
    """The balance pays the client's sold orders, the oldest first (whole or the part the balance has). Returns the orders paid."""
    return _locked(_settle)(conn, users.normalize(login), now, author, today)


def _bonus_back(conn, login: str, order: dict, amount: float, now: str, author: str) -> float:
    """An order paid above its sum (cancelled, deleted, fewer tyres): its payment by the bonus of «Программы (KPI)» goes back to the BONUS
    balance first (b2b_kpi.return_bonus: the «bonus_pay» undone, a part of it kept) — a bonus never turns into money: only what is left
    of the overpayment, the live money, goes to the money balance. Returns the sum given back to the bonus balance."""
    left = _round(amount)
    back = 0.0
    if left <= CENT:
        return 0.0
    ids = order["ids"]
    rows = conn.execute("SELECT id, amount FROM b2b_money WHERE login = ? AND kind = 'bonus_pay' AND undone_at = '' AND order_id IN (%s) "
                        "ORDER BY id DESC" % ",".join("?" * len(ids)), [login] + list(ids)).fetchall()
    if not rows:
        return 0.0
    from . import b2b_kpi
    for entry, paid in rows:
        if left <= CENT:
            break
        take = _round(min(left, float(paid)))
        b2b_kpi.return_bonus(conn, int(entry), take, now, author)
        _audit(conn, now, author, "b2b_money_undo", {"login": login, "kind": "bonus_pay", "amount": take, "order": order["id"],
                                                     "reason": "переплата заказа — бонус вернулся на бонусный баланс", "refunds": 0})
        left = _round(left - take)
        back = _round(back + take)
    return back


def _settle(conn, login: str, now: str, author: str, today: str) -> List[int]:
    login = users.normalize(login)
    for o in orders(conn, login):                               # the owner 2026-12-09: an overpayment goes back to the balance by itself
        if o["over"] > CENT:
            over = _round(o["over"] - _bonus_back(conn, login, o, o["over"], now, author))   # the bonus part — to the bonus balance
            if over <= CENT:
                continue
            _add(conn, login, "refund", over, o["id"], (today or now)[:10], "переплата заказа — на баланс автоматически", now, author)
            _audit(conn, now, author, "b2b_money", {"login": login, "kind": "refund", "amount": over, "order": o["id"],
                                                    "day": (today or now)[:10], "comment": "автоматически"})
    bal = balance(conn, login)
    done = []
    for o in sorted((o for o in orders(conn, login) if o["state"] == "sold" and o["due"] > CENT), key=lambda o: o["id"]):
        if bal <= CENT:
            break
        amount = _round(min(bal, o["due"]))
        day = (today or now)[:10]
        _add(conn, login, "balance_pay", amount, o["id"], day, "оплата с баланса, сначала старые", now, author)
        _audit(conn, now, author, "b2b_money", {"login": login, "kind": "balance_pay", "amount": amount, "order": o["id"],
                                                "day": day, "comment": "автоматически"})
        bal = _round(bal - amount)
        done.append(o["id"])
    return done


def move_over(conn, first: int, rest: int, now: str, author: str) -> float:
    """«Получил частично» (order_arrive, in its transaction): what the first order is now paid over its tyres pays the order of the rest —
    back to the balance and from it at once: the balance, the debt and ДДС stay as they were. Returns the sum moved."""
    row = conn.execute("SELECT login FROM shop_order WHERE order_id = ?", (int(first),)).fetchone()
    one, other = (order_pay(conn, first), order_pay(conn, rest)) if row else (None, None)
    if one and one["over"] > CENT:                              # the bonus part of the overpayment goes back to the bonus balance, never moved
        _bonus_back(conn, users.normalize(row[0]), one, one["over"], now, author)
        one = order_pay(conn, first)
    amount = _round(min(one["over"], other["due"])) if one and other else 0.0
    # only the money of this page goes: a transfer or a prepayment of the card is moved by order_partial._move_prepay
    amount = min(amount, _round(sum(_paid_by_order(conn, users.normalize(row[0])).get(i, 0.0) for i in one["ids"]))) if amount > CENT else 0.0
    if amount <= CENT:
        return 0.0
    login, day = users.normalize(row[0]), now[:10]
    for kind, order_id in (("refund", one["id"]), ("balance_pay", other["id"])):
        _add(conn, login, kind, amount, order_id, day, "приехало частично: оплата остатка", now, author)
        _audit(conn, now, author, "b2b_money", {"login": login, "kind": kind, "amount": amount, "order": order_id, "day": day,
                                                "comment": "приехало частично: оплата остатка"})
    return amount


def bonus_pay(conn, login: str, order_id, amount: float, day: str, comment: str, now: str, author: str) -> Tuple[int, float]:
    """«Списать бонус» of «Программы (KPI)» into an order (b2b_kpi.writeoff, in its write transaction): a payment of the order by the bonus —
    the order is paid on this sum («Ждут оплаты», the debt, the limit count it), no money moves: not in ДДС (dds_rows takes deposit / pay /
    withdraw), not in the balance; the profit counted the bonus once, when it was given. Never more than what is left to pay; a closed
    period never changes. Returns (the row, the order it lives in)."""
    login = users.normalize(login)
    order = _order_of(conn, login, order_id)
    if order is None:
        raise MoneyError("Такого заказа клиента нет (или он раньше даты «Считать с»).", "order")
    if order["state"] == "cancelled":
        raise MoneyError("Заказ отменён: оплата не нужна.", "order")
    if order["due"] <= CENT:
        raise MoneyError("Заказ №%d уже оплачен." % order["id"], "order")
    if amount > order["due"] + CENT:
        raise MoneyError("Больше, чем осталось оплатить по заказу №%d: %s ₽." % (order["id"], _rub(order["due"])), "amount")
    _check_open(conn, day, "оплата бонусом", now)
    entry = _add(conn, login, "bonus_pay", _round(amount), int(order["id"]), day, comment, now, author)
    _audit(conn, now, author, "b2b_money", {"login": login, "kind": "bonus_pay", "amount": _round(amount), "order": int(order["id"]),
                                            "day": day, "comment": comment})
    return entry, int(order["id"])


@_locked
def refund(conn, login: str, order_id, now: str, author: str, today: str = "") -> float:
    """«Вернуть на баланс» (the administrator): what an order paid above its sum — all it paid when it is cancelled or deleted — goes back
    to the client's balance (the next sold orders are paid from it). Returns the sum."""
    login = users.normalize(login)
    order = _order_of(conn, login, order_id)
    if order is None or order["over"] <= CENT:
        raise MoneyError("Переплаты по этому заказу нет.")
    day = (today or now)[:10]
    back = _bonus_back(conn, login, order, order["over"], now, author)   # the bonus part — to the bonus balance, never money
    over = _round(order["over"] - back)
    if over <= CENT:
        return back
    _add(conn, login, "refund", over, order["id"], day, "переплата заказа", now, author)
    _audit(conn, now, author, "b2b_money", {"login": login, "kind": "refund", "amount": over, "order": order["id"], "day": day,
                                            "comment": "переплата возвращена на баланс"})
    return _round(over + back)


def settle_all(conn, now: str, today: str = "") -> int:
    """The hourly tick: every client with money here — an overpayment back to the balance, then the balance pays its sold orders.
    Returns how many orders were paid."""
    logins = [r[0] for r in conn.execute("SELECT DISTINCT login FROM b2b_money WHERE undone_at = ''")]
    return sum(len(settle(conn, login, now, today=today)) for login in logins)


# ---- «Финансы → ДДС» (the owner 2026-12-09) ---------------------------------------------------------------------------------------

DDS_ARTICLES = {"deposit": "Аванс B2B-клиента", "pay": "Оплата B2B-заказа", "withdraw": "Возврат B2B-клиенту"}


def counted_orders(conn) -> set:
    """The orders whose money ДДС takes from here (not from their sale): the catalog orders from «Считать с» and the orders they were
    merged into."""
    since = settings(conn)["since"]
    targets = _targets(conn)
    return {targets.get(int(r[0]), int(r[0])) for r in conn.execute("SELECT order_id FROM shop_order WHERE substr(created_at, 1, 10) >= ?",
                                                                       (since,))}


def dds_rows(conn, auto_from: str) -> Dict[str, dict]:
    """The rows of finance_auto: each live advance and payment apart — income on its day into its wallet; each return to the client — an
    expense out of its wallet. A payment from the balance moves no money (the advance came in already)."""
    from . import finance_ledger as fl
    out: Dict[str, dict] = {}
    for eid, login, kind, amount, order_id, day, wallet in conn.execute(
            "SELECT id, login, kind, amount, order_id, day, wallet FROM b2b_money WHERE undone_at = '' AND kind IN ('deposit', 'pay', 'withdraw') "
            "AND day >= ?", (auto_from,)):
        key = "b:%d:%s" % (eid, kind)
        wallet = wallet or fl.NONE
        row = {"key": key, "day": day, "amount": round(float(amount), 2), "article": DDS_ARTICLES[kind], "order_id": order_id,
               "comment": "B2B-клиент %s" % login, "wallet_from": fl.OUTSIDE, "wallet_to": fl.OUTSIDE, "kind": "income"}
        if kind == "withdraw":
            row.update(kind="expense", wallet_from=wallet)
        else:
            row.update(wallet_to=wallet)
        out[key] = row
    return out


def clean_limit(value) -> Optional[int]:
    """A limit typed by hand: whole roubles, or None (empty — by the level); raises MoneyError."""
    raw = str(value or "").strip().replace(" ", "").replace("\u00a0", "")
    if raw and (not raw.isdigit() or int(raw) > LIMIT_MAX):
        raise MoneyError("Лимит: целое число рублей или пусто (по уровню).", "limit")
    return int(raw) if raw else None


def set_limit(conn, login: str, value, now: str, author: str) -> bool:
    """The limit of the client by hand (the administrator); empty — by the level again. The journal: b2b_credit_limit."""
    login = users.normalize(login)
    new = clean_limit(value)
    was = manual_limit(conn, login)
    if new == was:
        return False
    conn.execute("INSERT INTO b2b_credit (login, limit_manual, updated_at, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT (login) DO UPDATE "
                 "SET limit_manual = excluded.limit_manual, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                 (login, new, now, author))
    _audit(conn, now, author, "b2b_credit_limit", {"login": login, "was": was, "now": new})
    conn.commit()
    return True


def entries(conn, login: str, limit: int = 200) -> List[dict]:
    rows = conn.execute("SELECT id, kind, amount, order_id, day, comment, at, author, undone_at, undone_by FROM b2b_money WHERE login = ? "
                        "ORDER BY id DESC LIMIT ?", (users.normalize(login), limit)).fetchall()
    return [{"id": r[0], "kind": r[1], "word": KINDS.get(r[1], r[1]), "amount": r[2], "order": r[3], "day": r[4], "comment": r[5],
             "at": r[6], "author": r[7], "undone_at": r[8], "undone_by": r[9]} for r in rows]


# ---- the office's list and the analytics ----------------------------------------------------------------------------------------

def figures(conn, logins: List[str], month: str) -> Dict[str, dict]:
    """The money of many clients for the list «Продажи → B2B» (summary of each)."""
    s = settings(conn)
    return {login: summary(conn, login, month, s) for login in logins}


def analytics(conn, since: str, until: str) -> dict:
    """«B2B → Аналитика» of the days since…until (both included): by month and by client — orders, pieces and ₽ ordered (orders created
    in the days, not cancelled), paid (payments of orders recorded on those days), the average order; the debt of each client now.
    Only the orders from «Считать с» (the same as the debts)."""
    s = settings(conn)
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn) if u["role"] == "client"}
    months: Dict[str, dict] = {}
    clients: Dict[str, dict] = {}

    def bucket(table, key):
        return table.setdefault(key, {"orders": 0, "pieces": 0, "sum": 0.0, "paid": 0.0})

    for login in names:
        for o in orders(conn, login):
            day = o["created_at"][:10]
            if o["state"] == "cancelled" or not since <= day <= until:
                continue
            for b in (bucket(months, day[:7]), bucket(clients, login)):
                b["orders"] += 1
                b["pieces"] += o["pieces"]
                b["sum"] += o["total"]
    pays = conn.execute("SELECT login, day, CASE kind WHEN 'refund' THEN -amount ELSE amount END FROM b2b_money "
                        "WHERE kind IN ('pay', 'balance_pay', 'bonus_pay', 'refund') AND undone_at = '' AND day BETWEEN ? AND ?",
                        (since, until)).fetchall()
    for login, day, amount in pays:                             # a payment given back to the balance («refund») is not paid
        bucket(months, day[:7])["paid"] += float(amount)
        bucket(clients, login)["paid"] += float(amount)
    month = until[:7]
    rows = []
    for login in sorted(set(clients) | set(names), key=lambda x: names.get(x, x).casefold()):
        b = clients.get(login, {"orders": 0, "pieces": 0, "sum": 0.0, "paid": 0.0})
        debt = summary(conn, login, month, s)["debt"]
        if not b["orders"] and not b["paid"] and not debt:
            continue
        rows.append(dict(b, login=login, name=names.get(login, login), debt=debt, avg=round(b["sum"] / b["orders"]) if b["orders"] else 0))
    by_month = [dict(months[m], month=m, avg=round(months[m]["sum"] / months[m]["orders"]) if months[m]["orders"] else 0)
                for m in sorted(months)]
    total = {k: sum(r[k] for r in by_month) for k in ("orders", "pieces", "sum", "paid")}
    total["avg"] = round(total["sum"] / total["orders"]) if total["orders"] else 0
    total["debt"] = _round(sum(r["debt"] for r in rows))
    return {"months": by_month, "clients": rows, "total": total, "since": since, "until": until, "counted_from": s["since"]}


def _rub(value) -> str:
    return "{:,.2f}".format(float(value)).replace(",", " ").replace(".00", "").replace(".", ",")
