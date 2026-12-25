"""«B2B → Программы» (the owner 2026-12-07, plans/2026-12-07-b2b-growth.md «2в. ВЕРСИЯ 3»): the programs of the B2B clients.

A B2B client may work in three formats at once (ticks of the client, b2b_program_client): «Продаёт» (sells our tyres to its own clients),
«Выдаёт» (a point of issue of our orders) and «Передаёт» (hands its clients over to us). Only «Продаёт» acts here (model 1); «Выдаёт» and
«Передаёт» are ticks only, their money comes with the next PR (b2b_program_month.kind «issued», the setting «hand_bonus» are kept for them).

«Продаёт»: the client's price of a tyre = our price of the brand by the conditions of an Avito channel (the base of «Каналы продаж →
Панель клиента (B2B)», by default the main account 1; pricing.position_price with that account's settings, the feed's rule) × (1 − the
discount of the client's level) (channels.b2b_level_pct, the owner 2026-12-08 «вариант Б»), up to tens. A brand switched on in the panel
with no condition goes at the supplier's price. The level of a month comes from the month before: N orders OR M tyres the client BOUGHT
(the sales of its catalog orders, «Выполнено» / «Отправлен в ТК», not reversed); four levels Старт / Партнёр / Ключевой / Флагман, the
thresholds and the discounts are settings. The first month of a client is the setting «first»; a level never falls more than one step a
month; the administrator may set a month's level by hand with a reason or pin a level («закрепить»: the recount does not change it). A hidden guard per position: our earning of a tyre
— (the client's price − MIM) + MIM × «Итого %» of «Условия расчёта» (calc_terms.pick as it counts: the order card's rule) — is never below
`guard_pct` % of MIM: the discount shrinks to it, the client sees only its price.

Everything is off by default: the switch of the section (settings «on») AND the tick «Продаёт» of the client; off — the client's prices are
its conditions (client_terms) as before, byte for byte. The client sees its price, the recommended price (= Avito) and its gain; never the
purchase, our earning or the supplier's percents. One tyre — one payment: an order of the client's catalog priced by the program is a sale of
the partner (its gain is the discount), it never pays for an issue (`payout_refused`, for the next PR)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_CEILING
from typing import Dict, List, Optional, Tuple

from . import store, users

SETTINGS_KEY = "b2b_program"
# the owner's figures of 2026-12-07 as the first values of the settings (changed in «B2B → Программы»; the program itself is off)
# 2026-12-08 (the owner): «от N заказов ИЛИ M шин в месяц», the discount of the price; «Флагман» approved with these figures
DEFAULTS = {"on": False,
            "tiers": [{"code": "start", "name": "Старт", "from": 0, "orders": 0, "pct": 1.5},
                      {"code": "partner", "name": "Партнёр", "from": 20, "orders": 5, "pct": 3.0},
                      {"code": "key", "name": "Ключевой", "from": 36, "orders": 10, "pct": 4.0},
                      {"code": "flagman", "name": "Флагман", "from": 72, "orders": 20, "pct": 5.0}],
            "first": "start", "guard_pct": 3.0,          # the first month «Старт» (the owner 2026-12-09)
            "hand_bonus": ""}                    # «Передаёт» (the next PR): the sum is not approved yet — empty
CODES = ("start", "partner", "key", "flagman")
ORDERS_MAX = 1000
PCT_MAX = 30.0
GUARD_MAX = 50.0
FROM_MAX = 10000
NAME_MAX = 30
REASON_MAX = 300
MODELS = (("sells", "Продаёт", "покупает у нас по цене ниже Авито и продаёт своим клиентам"),
          ("issues", "Выдаёт", "пункт B2B-партнёра: выдаёт наши заказы — расчёт за выдачу появится следующим этапом"),
          ("hands", "Передаёт", "передаёт нам своих клиентов (кнопка «Передать клиента» в его кабинете) — бонус за шину, «B2B → Передачи»"))
SOURCES = {"first": "первый месяц", "recount": "пересчёт 1-го числа", "manual": "вручную", "pinned": "закреплён",
           "kpi": "программа KPI"}         # b2b_kpi: the reward «уровень выше»
CANCELLED = "Отменён"
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_NUMBER = re.compile(r"^\d{1,5}(?:[.,]\d{1,2})?$")


class ProgramError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


# ---- the settings -----------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    """The settings as they act now (DEFAULTS where nothing is saved)."""
    raw = store.get_state(conn, SETTINGS_KEY)
    out = json.loads(json.dumps(DEFAULTS))
    try:
        saved = json.loads(raw) if raw else {}
    except ValueError:
        saved = {}
    if isinstance(saved, dict):
        for key in ("on", "first", "guard_pct", "hand_bonus"):
            if key in saved:
                out[key] = saved[key]
        if isinstance(saved.get("tiers"), list):              # by the code: a level saved before (3 levels, no orders) keeps its figures
            by_code = {t.get("code"): t for t in saved["tiers"] if isinstance(t, dict)}
            out["tiers"] = [dict(d, **{k: v for k, v in by_code.get(d["code"], {}).items() if k in d}) for d in out["tiers"]]
            for i in range(1, len(out["tiers"])):              # an old «Ключевой» from ≥ 72: the thresholds still grow
                for key in ("from", "orders"):
                    if int(out["tiers"][i][key]) <= int(out["tiers"][i - 1][key]):
                        out["tiers"][i][key] = int(out["tiers"][i - 1][key]) + 1
    return out


def enabled(conn) -> bool:
    return bool(settings(conn).get("on"))


def tier_info(s: dict, code: str) -> dict:
    for t in s["tiers"]:
        if t["code"] == code:
            return t
    return s["tiers"][0]


def _number(value, field: str, low: float, high: float, text: str) -> float:
    raw = str(value or "").strip().replace(" ", "")
    if not _NUMBER.match(raw):
        raise ProgramError(text, field)
    number = float(raw.replace(",", "."))
    if not low <= number <= high:
        raise ProgramError(text, field)
    return number


def clean_settings(form, current: dict) -> dict:
    """The settings typed in «B2B → Программы» (the form's fields), checked; raises ProgramError."""
    out = json.loads(json.dumps(current))
    out["on"] = form.get("on") == "1"
    tiers = []
    for i, code in enumerate(CODES):
        name = " ".join(str(form.get("name_" + code) or "").split())[:NAME_MAX] or DEFAULTS["tiers"][i]["name"]
        pct = _number(form.get("pct_" + code), "pct_" + code, 0, PCT_MAX, "Скидка уровня: число от 0 до %g %%." % PCT_MAX)
        low = 0 if i == 0 else int(_number(form.get("from_" + code), "from_" + code, 1, FROM_MAX,
                                           "Порог уровня: целое число шин от 1 до %d." % FROM_MAX))
        few = 0 if i == 0 else int(_number(form.get("orders_" + code), "orders_" + code, 1, ORDERS_MAX,
                                           "Порог уровня: целое число заказов от 1 до %d." % ORDERS_MAX))
        tiers.append({"code": code, "name": name, "from": low, "orders": few, "pct": pct})
    for i in range(1, len(tiers)):
        for key, field in (("from", "from_"), ("orders", "orders_")):
            if not tiers[i - 1][key] < tiers[i][key]:
                raise ProgramError("Пороги уровней должны расти: «%s» больше «%s»." % (tiers[i]["name"], tiers[i - 1]["name"]),
                                   field + tiers[i]["code"])
    out["tiers"] = tiers
    first = str(form.get("first") or "")
    out["first"] = first if first in CODES else current["first"]
    out["guard_pct"] = _number(form.get("guard_pct"), "guard_pct", 0, GUARD_MAX, "Предохранитель: число от 0 до %g %%." % GUARD_MAX)
    out["hand_bonus"] = current.get("hand_bonus", "")       # not used: «Передаёт» is paid by the rates of b2b_referral (2026-12-08)
    return out


def save_settings(conn, form, now: str, author: str) -> bool:
    """Saves the settings; the journal gets «было → стало». False: nothing changed."""
    was = settings(conn)
    new = clean_settings(form, was)
    if new == was:
        return False
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (SETTINGS_KEY, json.dumps(new, ensure_ascii=False)))
    if new["on"] and not was["on"]:                          # the program starts acting now for every client with «Продаёт»
        for login in sellers(conn):
            _start(conn, login, new, now, author)
    store.write_audit(conn, now, author, "b2b_program_settings", {"was": was, "now": new})       # commits
    return True


def _start(conn, login: str, s: dict, now: str, author: str) -> None:
    """The program begins to act for the client (the switch on AND «Продаёт»): its first month is this one, the level «first». Once: a
    client that already has a month keeps it (turned off and on again — the rule goes on from the months it has)."""
    if conn.execute("SELECT 1 FROM b2b_program_month WHERE login = ? AND kind = 'bought'", (login,)).fetchone():
        return
    conn.execute("INSERT OR IGNORE INTO b2b_program_month (login, month, kind, tier, count, source, reason, at, author) "
                 "VALUES (?, ?, 'bought', ?, 0, 'first', '', ?, ?)", (login, now[:7], s["first"], now, author))
    conn.execute("UPDATE b2b_program_client SET sells_since = ? WHERE login = ? AND sells_since = ''", (now[:10], login))


# ---- the formats of a client --------------------------------------------------------------------------------------------------------

def models(conn, login: str) -> dict:
    row = conn.execute("SELECT sells, issues, hands, sells_since FROM b2b_program_client WHERE login = ?", (users.normalize(login),)).fetchone()
    return {"sells": bool(row and row[0]), "issues": bool(row and row[1]), "hands": bool(row and row[2]), "sells_since": row[3] if row else ""}


def set_models(conn, login: str, form, now: str, author: str) -> bool:
    """The ticks «Продаёт» / «Выдаёт» / «Передаёт» of a client (any together). The first month starts when the program really acts for
    the client (_start: «Продаёт» AND the section's switch; a tick while the switch is off starts nothing). The journal: b2b_program_models."""
    login = users.normalize(login)
    was = models(conn, login)
    new = {k: form.get(k) == "1" for k, _n, _h in MODELS}
    if all(new[k] == was[k] for k in new):
        return False
    since = was["sells_since"]
    conn.execute("INSERT INTO b2b_program_client (login, sells, issues, hands, sells_since, updated_at, updated_by) VALUES (?,?,?,?,?,?,?) "
                 "ON CONFLICT (login) DO UPDATE SET sells = excluded.sells, issues = excluded.issues, hands = excluded.hands, "
                 "sells_since = excluded.sells_since, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                 (login, int(new["sells"]), int(new["issues"]), int(new["hands"]), since, now, author))
    s = settings(conn)
    if new["sells"] and s["on"]:
        _start(conn, login, s, now, author)
    store.write_audit(conn, now, author, "b2b_program_models", {"login": login, "was": {k: was[k] for k in new}, "now": new})
    return True


def sells(conn, login: str) -> bool:
    """The program prices this client now: the section's switch AND the client's «Продаёт»."""
    return enabled(conn) and models(conn, login)["sells"]


def sellers(conn) -> List[str]:
    return [r[0] for r in conn.execute("SELECT login FROM b2b_program_client WHERE sells = 1 ORDER BY login")]


# ---- the months and the levels ------------------------------------------------------------------------------------------------------

def month_of(day: str) -> str:
    return str(day)[:7]


def prev_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return "%04d-%02d" % ((y - 1, 12) if m == 1 else (y, m - 1))


def next_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return "%04d-%02d" % ((y + 1, 1) if m == 12 else (y, m + 1))


def _order_sales(conn, login: str) -> Dict[int, List[int]]:
    """Each catalog order of the client that counts for its level → the ids of its sales: priced by «Продаёт» for a client that sells;
    every catalog order for any other client (its level in «Личный кабинет», 2026-12-09)."""
    out: Dict[int, List[int]] = {}
    only = " AND EXISTS (SELECT 1 FROM b2b_program_line l WHERE l.order_id = so.order_id)" if models(conn, login)["sells"] else ""
    for order_id, raw in conn.execute("SELECT c.id, c.sale_ids FROM shop_order so JOIN order_card c ON c.id = so.order_id WHERE so.login = ?"
                                      + only, (users.normalize(login),)):
        try:
            ids = [int(i) for i in json.loads(raw or "[]") if int(i) > 0]
        except (TypeError, ValueError):
            continue
        if ids:
            out[int(order_id)] = ids
    return out


def counts(conn, login: str, month: str) -> Tuple[int, int]:
    """(orders, tyres) the client bought in the month by the program: the pieces of the live sales (not reversed) of its catalog orders
    priced by «Продаёт» (b2b_program_line; written on «Выполнено» / «Отправлен в ТК», the day of the sale); an order counts in the month
    of a sale of it with pieces."""
    from .order_arrive import roots
    orders_n = tyres = 0
    one = roots(conn)                                         # an order that came in parts («Получил частично») is one order
    grouped: Dict[int, List[int]] = {}
    for order_id, sales in _order_sales(conn, login).items():
        grouped.setdefault(one.get(order_id, order_id), []).extend(sales)
    for ids in grouped.values():
        got = 0
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            got += conn.execute("SELECT COALESCE(SUM(pieces), 0) FROM sale WHERE reversed_at IS NULL AND substr(day, 1, 7) = ? AND id IN (%s)"
                                % ",".join("?" * len(chunk)), [month] + chunk).fetchone()[0]
        if got > 0:
            orders_n += 1
            tyres += int(got)
    return orders_n, tyres


def bought(conn, login: str, month: str) -> int:
    """Tyres the client bought in the month by the program (counts)."""
    return counts(conn, login, month)[1]


def tier_by_count(s: dict, count: int, orders_n: int = 0) -> str:
    """The highest level reached by the tyres OR by the orders of a month (the owner 2026-12-08)."""
    code = CODES[0]
    for t in s["tiers"]:
        need_orders = int(t.get("orders") or 0)
        if count >= int(t["from"]) or (need_orders and orders_n >= need_orders):
            code = t["code"]
    return code


def step(s: dict, was: str, count: int, orders_n: int = 0) -> str:
    """The level of the next month: by the tyres or the orders bought; up any number of steps, down one step at most."""
    got = CODES.index(tier_by_count(s, count, orders_n))
    before = CODES.index(was) if was in CODES else 0
    return CODES[got] if got >= before else CODES[max(got, before - 1)]


def _stored(conn, login: str, month: str) -> Optional[dict]:
    row = conn.execute("SELECT tier, count, source, reason, at, author, orders FROM b2b_program_month WHERE login = ? AND month = ? "
                       "AND kind = 'bought'", (login, month)).fetchone()
    if row is None:
        return None
    return {"month": month, "code": row[0], "count": row[1], "source": row[2], "reason": row[3], "at": row[4], "author": row[5],
            "orders": row[6], "stored": True}


def _first_month(conn, login: str) -> Optional[str]:
    row = conn.execute("SELECT MIN(month) FROM b2b_program_month WHERE login = ? AND kind = 'bought'", (login,)).fetchone()
    return row[0] if row and row[0] else None


def _computed(conn, login: str, month: str, s: dict) -> dict:
    """The level of the month by the rule (its own stored row not looked at): the first month or the step from the month before."""
    first = _first_month(conn, login)
    if first is None and not models(conn, login)["sells"]:     # a client without «Продаёт»: its level by the month before, no history
        orders_n, count = counts(conn, login, prev_month(month))
        return {"month": month, "code": tier_by_count(s, count, orders_n), "count": count, "orders": orders_n, "source": "recount",
                "reason": "", "stored": False}
    if first is None or month <= first:
        return {"month": month, "code": s["first"], "count": 0, "orders": 0, "source": "first", "reason": "", "stored": False}
    was = tier_of(conn, login, prev_month(month), s)
    orders_n, count = counts(conn, login, prev_month(month))
    return {"month": month, "code": step(s, was["code"], count, orders_n), "count": count, "orders": orders_n, "source": "recount",
            "reason": "", "stored": False, "was": was["code"]}


def pin_of(conn, login: str) -> Optional[dict]:
    """The level the administrator pinned to the client («закрепить», a priority over the recount) or None."""
    row = conn.execute("SELECT pin_tier, pin_since, pin_reason FROM b2b_program_client WHERE login = ?", (users.normalize(login),)).fetchone()
    if not row or row[0] not in CODES:
        return None
    return {"code": row[0], "since": row[1], "reason": row[2]}


def _pinned(conn, login: str, month: str) -> Optional[dict]:
    pin = pin_of(conn, login)
    if pin is None or month < (pin["since"] or ""):
        return None
    stored = _stored(conn, login, month) or {}
    return {"month": month, "code": pin["code"], "count": stored.get("count", 0), "orders": stored.get("orders", 0), "source": "pinned",
            "reason": pin["reason"], "stored": True, "pinned": True}


def tier_of(conn, login: str, month: str, s: Optional[dict] = None) -> dict:
    """The client's level of a month: the stored one (the recount of the 1st, the first month, a hand change), else as the rule gives it
    (the recount has not run yet: the same figures it will write)."""
    s = s or settings(conn)
    login = users.normalize(login)
    found = _pinned(conn, login, month) or _stored(conn, login, month) or _computed(conn, login, month, s)
    return dict(found, name=tier_info(s, found["code"])["name"], pct=float(tier_info(s, found["code"])["pct"]))


def recount(conn, month: str, now: str, apply: bool = True) -> List[dict]:
    """The levels of `month` of every client with «Продаёт» (the 1st: by the tyres of the month before). `apply`: written where the month
    has no row yet (a hand change or the first month stays); False — only shown («Проверить на прошлом месяце»). Idempotent: the hourly
    tick calls it, the first pass of the month writes."""
    s = settings(conn)
    out = []
    for login in sellers(conn):
        stored = _stored(conn, login, month)
        computed = _pinned(conn, login, month) or _computed(conn, login, month, s)     # a pinned level is written as it is
        if apply and stored is None:
            conn.execute("INSERT OR IGNORE INTO b2b_program_month (login, month, kind, tier, count, orders, source, reason, at, author) "
                         "VALUES (?, ?, 'bought', ?, ?, ?, ?, ?, ?, 'system')",
                         (login, month, computed["code"], computed["count"], computed.get("orders", 0), computed["source"],
                          computed["reason"] if computed["source"] == "pinned" else "", now))
        out.append({"login": login, "stored": stored, "computed": computed,
                    "now": (stored or computed)["code"] if apply else computed["code"],
                    "changed": stored is not None and stored["code"] != computed["code"]})
    if apply:
        conn.commit()
    return out


def set_tier(conn, login: str, code: str, reason, month: str, now: str, author: str, source: str = "manual") -> None:
    """The office sets the client's level of the month by hand; the reason is needed. The journal: b2b_program_tier. `source` «kpi»: the
    reward of a program of «Программы (KPI)» (b2b_kpi)."""
    login = users.normalize(login)
    if code not in CODES:
        raise ProgramError("Выберите уровень.", "tier")
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise ProgramError("Напишите причину: она попадёт в журнал.", "reason")
    if pin_of(conn, login) is not None:
        raise ProgramError("Уровень закреплён: сначала снимите закрепление.", "tier")
    s = settings(conn)
    was = tier_of(conn, login, month, s)
    conn.execute("INSERT OR REPLACE INTO b2b_program_month (login, month, kind, tier, count, orders, source, reason, at, author) "
                 "VALUES (?, ?, 'bought', ?, ?, ?, ?, ?, ?, ?)",
                 (login, month, code, was.get("count", 0), was.get("orders", 0), source if source in SOURCES else "manual", reason, now, author))
    store.write_audit(conn, now, author, "b2b_program_tier", {"login": login, "month": month, "was": was["code"], "now": code, "reason": reason})


def set_pin(conn, login: str, code: str, reason, month: str, now: str, author: str) -> bool:
    """«Закрепить уровень» (the owner 2026-12-08: the administrator sets the level and its priority): from `month` on the client has the
    level `code` whatever it bought, the recount of the 1st does not change it; a reason is needed. `code` '' — «Снять закрепление»: the
    month stays at the pinned level (written), the recount goes on from it next month. The journal: b2b_program_pin. False: nothing changed."""
    login = users.normalize(login)
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    was = pin_of(conn, login)
    if code:
        if code not in CODES:
            raise ProgramError("Выберите уровень.", "pin")
        if not reason:
            raise ProgramError("Напишите причину: она попадёт в журнал.", "pin_reason")
        if was and was["code"] == code:
            return False
        conn.execute("INSERT INTO b2b_program_client (login, pin_tier, pin_since, pin_reason, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT (login) DO UPDATE SET pin_tier = excluded.pin_tier, pin_since = excluded.pin_since, "
                     "pin_reason = excluded.pin_reason, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                     (login, code, month, reason, now, author))
    else:
        if was is None:
            return False
        month_row = _stored(conn, login, month) or {}
        conn.execute("INSERT OR REPLACE INTO b2b_program_month (login, month, kind, tier, count, orders, source, reason, at, author) "
                     "VALUES (?, ?, 'bought', ?, ?, ?, 'pinned', ?, ?, ?)",
                     (login, month, was["code"], month_row.get("count", 0), month_row.get("orders", 0), was["reason"], now, author))
        conn.execute("UPDATE b2b_program_client SET pin_tier = '', pin_since = '', pin_reason = '', updated_at = ?, updated_by = ? WHERE login = ?",
                     (now, author, login))
    store.write_audit(conn, now, author, "b2b_program_pin", {"login": login, "month": month, "was": was["code"] if was else "",
                                                             "now": code, "reason": reason})
    return True


START_REASON = "задан при создании клиента"


def clean_start(form) -> Tuple[str, bool]:
    """«Уровень B2B» of «Новый клиент»: ('' — авто по объёму, or a level's code; pinned). Raises ProgramError."""
    code = str(form.get("tier") or "")
    if code and code not in CODES:
        raise ProgramError("Уровень: выберите из списка.", "tier")
    return code, bool(code) and form.get("pin") == "1"


def start_level(conn, login: str, code: str, pin: bool, month: str, now: str, author: str) -> None:
    """The level chosen when the client is made: this month by hand (the recount goes on from it next month) or pinned. '' — nothing:
    the rule gives it (the first month — the setting «Уровень первого месяца»)."""
    if not code:
        return
    if pin:
        set_pin(conn, login, code, START_REASON, month, now, author)
    else:
        set_tier(conn, login, code, START_REASON, month, now, author)


def history(conn, login: str, limit: int = 24) -> List[dict]:
    s = settings(conn)
    rows = conn.execute("SELECT month FROM b2b_program_month WHERE login = ? AND kind = 'bought' ORDER BY month DESC LIMIT ?",
                        (users.normalize(login), limit)).fetchall()
    return [tier_of(conn, login, r[0], s) for r in rows]


def progress(conn, login: str, today: str, s: Optional[dict] = None) -> dict:
    """«Ваш уровень»: the level of this month, the tyres bought in it so far, the level they give next month and how many tyres are left
    to the next one (bought only; the issued ones come with «Выдаёт»)."""
    s = s or settings(conn)
    month = month_of(today)
    now = tier_of(conn, login, month, s)
    orders_n, count = counts(conn, login, month)
    nxt = now["code"] if now.get("pinned") else step(s, now["code"], count, orders_n)
    goals = [{"name": t["name"], "code": t["code"], "left": int(t["from"]) - count,
              "left_orders": max(0, int(t.get("orders") or 0) - orders_n)} for t in s["tiers"][CODES.index(nxt) + 1:]
             if not now.get("pinned")]                                  # a pinned level: the recount does not change it, no goals
    upper = goals[0] if goals else None
    top = int(tier_info(s, upper["code"])["from"]) if upper else 0
    top_orders = int(tier_info(s, upper["code"]).get("orders") or 0) if upper else 0
    bar = max(round(100 * count / top) if top else 0, round(100 * orders_n / top_orders) if top_orders else 0) if upper else 100
    return {"month": month, "tier": now, "bought": count, "orders": orders_n, "next": tier_info(s, nxt), "next_month": next_month(month),
            "goals": goals, "upper": upper, "left": upper["left"] if upper else 0, "pinned": bool(now.get("pinned")),
            "bar": min(100, bar),
            "issued": None}                                            # «Выдаёт»: the next PR


# ---- the price -------------------------------------------------------------------------------------------------------------------

def _up_to_tens(value: Decimal) -> int:
    return int((value / Decimal(10)).to_integral_value(rounding=ROUND_CEILING)) * 10


def floor_of(mim: float, earn_pct: float, guard_pct: float) -> int:
    """The lowest price of one tyre for a partner: never below the purchase (MIM), and our earning ((price − MIM) + MIM × earn_pct %, the
    owner's formula with the bonus and ЕЖ) not below guard_pct % of MIM; up to tens."""
    by_rule = Decimal(str(mim)) * (Decimal(1) + (Decimal(str(guard_pct)) - Decimal(str(earn_pct))) / Decimal(100))
    return _up_to_tens(max(Decimal(str(mim)), by_rule))


def level_price(rec: int, pct: float) -> int:
    """Our Avito price × (1 − the level's %), up to tens (channels.b2b_level_pct: the one rule of the level's discount)."""
    from .channels import b2b_level_pct
    return _up_to_tens(Decimal(str(rec)) * (Decimal(1) + Decimal(str(b2b_level_pct(0.0, pct))) / Decimal(100)))


def program_price(rec: Optional[int], mim: float, pct: float, earn_pct: float, guard_pct: float) -> Optional[Tuple[int, bool]]:
    """(the client's price, the guard acted) of one tyre: `rec` (our Avito price) − the level's `pct`, up to tens, never below floor_of.
    None: no Avito price, no purchase, or the Avito price itself below the floor (an old or an own price: not sold by the program)."""
    if not rec or rec <= 0 or not mim or mim <= 0:
        return None
    floor = floor_of(mim, earn_pct, guard_pct)
    if int(rec) < floor:
        return None
    price = level_price(rec, pct)
    guarded = price < floor
    return (min(max(price, floor), int(rec)), guarded)


@dataclass
class Pricer:
    """The prices of one client in one request: the level's discount, our Avito price of each position, the guard by «Условия расчёта»."""
    pct: float
    guard_pct: float
    day: str
    tier: str
    _conn: object = None
    _eff: object = None
    _plus: Optional[frozenset] = None
    _terms: Optional[list] = None
    _pricing: object = None
    _client_on: frozenset = frozenset()     # client_brands: the brands switched on for this client only (no % — the supplier's price)

    def _priced(self, offer) -> Tuple[Optional[int], bool]:
        """(our price of one tyre by the conditions of the Avito channel, it is the supplier's price): the feed's rule of the base account
        of «Панель клиента (B2B)» (by default the main one); a brand switched on in the panel with no condition — the supplier's price,
        up to tens (True)."""
        from .pricing import position_price
        if self._plus is None:
            self._load()
        try:
            price = position_price(offer, self._eff) if self._eff is not None else None
        except Exception:
            price = None
        if price is None and (offer.brand_key in self._plus or self._on(offer)) and offer.base_price and offer.base_price > 0:
            return _up_to_tens(Decimal(str(offer.base_price))), True
        return price, False

    def _on(self, offer) -> bool:
        if not self._client_on:
            return False
        from .panel.client_catalog import bare_brand
        return bare_brand(offer.brand_key) in self._client_on

    def avito_seasons(self, bare: str) -> frozenset:
        """The seasons of a brand (bare key) _priced gives our Avito price for by its brand × season rule (the very rule position_price
        reads): price() takes that price before the client's own % (client_brands words it, the owner 2026-12-22). Own prices of single
        positions are not counted here."""
        if self._plus is None:
            self._load()
        if self._eff is None:
            return frozenset()
        from .panel.client_catalog import bare_brand
        return frozenset(getattr(season, "value", season) for key, season in self._eff.pricing if bare_brand(key) == bare)

    def rec(self, offer) -> Optional[int]:
        """Our price of one tyre by the conditions of the Avito channel (the recommended price the client sees)."""
        return self._priced(offer)[0]

    def earn_pct(self, offer) -> float:
        """«Итого %» of «Условия расчёта» for the position as it counts (bonus or discount brand): the order card's rule; none → 0."""
        from . import calc_terms
        from .panel.economics_view import season_of
        if self._terms is None:
            self._terms = calc_terms.list_terms(self._conn)
            self._pricing = calc_terms.pricing_of(self._conn)
        term = calc_terms.pick(self._terms, offer.brand_key, season_of(offer), offer.diameter, self.day, self._pricing)
        return float(term["supplier_counted"] + term["our_pct"]) if term and not term.get("general") else 0.0   # the floor as before 2026-12-24

    def _load(self) -> None:
        from . import channels, connections, order_offers
        from .settings_store import active_settings
        self._eff, self._plus = None, frozenset()
        try:
            self._plus = channels.b2b_terms(self._conn).plus
            account = channels.account_of(channels.b2b_base(self._conn))
            if account is None:
                account = order_offers.account_for(self._conn)             # by default the main account (1)
            general = active_settings(self._conn)
        except Exception:
            return
        self._eff = general if account is None else connections.effective_settings(self._conn, account, general)

    def below_floor(self, offer) -> Optional[dict]:
        """{"rec", "floor"} when our Avito price of the position is below the partner's floor (the office's list «не показываются»)."""
        rec, supplier = self._priced(offer)
        mim = float(offer.base_price or 0)
        if not rec or mim <= 0 or supplier:
            return None
        floor = floor_of(mim, self.earn_pct(offer), self.guard_pct)
        return {"rec": int(rec), "floor": floor} if int(rec) < floor else None

    def price(self, offer, own: Optional[int] = None) -> Optional[Tuple[int, int, bool]]:
        """(the client's price, the recommended price, the guard acted) or None (no Avito price: not sold by the program). `own`: the price
        by the client's own % of a brand we have no % of (client_catalog.own_price; the owner 2026-12-20): it is the price where Avito gives
        none, with no level's discount, never below the purchase. An Avito price of ours (the account's own brand) stays the first."""
        rec, supplier = self._priced(offer)
        mine = None
        if own is not None:
            least = _up_to_tens(Decimal(str(offer.base_price)))
            mine = max(int(own), least), max(int(own), least), int(own) < least
            if rec is None or supplier:
                return mine
        if supplier:                       # a brand with no condition: the supplier's price, no level's discount; the guard still acts
            floor = floor_of(float(offer.base_price), self.earn_pct(offer), self.guard_pct)
            return (max(int(rec), floor), max(int(rec), floor), floor > int(rec))
        got = program_price(rec, float(offer.base_price or 0), self.pct, self.earn_pct(offer), self.guard_pct)
        return mine if got is None else (got[0], int(rec), got[1])


def below_floor(conn, offers, today: str, limit: int = 50) -> dict:
    """«B2B → Программы»: the positions with stock a partner of «Продаёт» is not shown because our Avito price is below the floor (the
    purchase or the guard): {"count", "rows": [{name, rec, floor, mim}] (the first `limit`)}. The floor does not depend on the level."""
    s = settings(conn)
    p = Pricer(pct=0.0, guard_pct=float(s["guard_pct"]), day=today[:10], tier="", _conn=conn)
    rows = []
    for offer in offers:
        if offer.stock <= 0:
            continue
        got = p.below_floor(offer)
        if got:
            rows.append(dict(got, name=offer.name_orig or offer.name, mim=float(offer.base_price)))
    rows.sort(key=lambda r: r["floor"] - r["rec"], reverse=True)
    return {"count": len(rows), "rows": rows[:limit]}


def pricer(conn, login: str, today: str) -> Optional[Pricer]:
    """The program's prices for the client now, or None: the program is off or the client does not «Продаёт» (its conditions price it)."""
    if not sells(conn, login):
        return None
    s = settings(conn)
    t = tier_of(conn, login, month_of(today), s)
    from .client_brands import on_set
    return Pricer(pct=t["pct"], guard_pct=float(s["guard_pct"]), day=today[:10], tier=t["code"], _conn=conn, _client_on=on_set(conn, login))


# ---- the orders -----------------------------------------------------------------------------------------------------------------

def record_lines(conn, order_id: int, login: str, lines, tier: str, now: str) -> None:
    """The program's prices of a placed order (shop_cart.place, in its transaction): per position the recommended price and the client's."""
    for goods_id, rec, price, guarded in lines:
        conn.execute("INSERT OR REPLACE INTO b2b_program_line (order_id, goods_id, login, tier, rec_unit, price_unit, guarded, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (order_id, str(goods_id), login, tier, int(rec), int(price), int(bool(guarded)), now))


def is_program_order(conn, order_id) -> bool:
    return conn.execute("SELECT 1 FROM b2b_program_line WHERE order_id = ? LIMIT 1", (int(order_id),)).fetchone() is not None


def payout_refused(conn, order_id) -> Optional[str]:
    """«Одна шина — одна оплата» (the owner 2026-12-07): the text why an issue of this order is not paid to a partner, or None. An order the
    partner bought by the program is its own sale (its gain is the discount): never a payment for an issue. The next PR («Выдаёт») asks."""
    if is_program_order(conn, order_id):
        return "Заказ куплен партнёром по программе «Продаёт»: выгода уже в его цене, выплата за выдачу не начисляется."
    return None


def order_view(conn, order_id) -> Optional[dict]:
    """The program's figures of one order as the client reads them: per position its price, the recommended price, the gain (the pieces
    and the price of the order as they are now); the totals. None: the order is not priced by the program."""
    from .shop_cart import _shown_name
    rows = conn.execute("SELECT i.name, i.code, i.qty, i.sale_unit, l.rec_unit FROM order_item i JOIN b2b_program_line l "
                        "ON l.order_id = i.order_id AND l.goods_id = i.goods_id WHERE i.order_id = ? AND i.qty > 0 ORDER BY i.id",
                        (int(order_id),)).fetchall()
    if not rows:
        return None
    items = [{"name": _shown_name({"name": n, "code": c}), "qty": int(q), "price": int(round(sale)), "rec": int(rec),
              "gain": max(0, int(rec) - int(round(sale))) * int(q)} for n, c, q, sale, rec in rows]      # a price raised above Avito: 0, never < 0
    price = sum(v["qty"] * v["price"] for v in items)
    rec = sum(v["qty"] * v["rec"] for v in items)
    gain = sum(v["gain"] for v in items)
    return {"items": items, "price": price, "rec": rec, "gain": gain, "gain_pct": round(100.0 * gain / rec, 1) if rec else 0.0}


def month_orders(conn, login: str, month: str) -> dict:
    """The client's orders of the catalog placed in the month and priced by the program, each with its figures; the totals count all but
    the cancelled ones. The one function of the client's cabinet and of the office (they agree to the rouble)."""
    from . import orders, shop_cart
    login = users.normalize(login)
    out = []
    for (order_id,) in conn.execute("SELECT DISTINCT so.order_id FROM shop_order so JOIN b2b_program_line l ON l.order_id = so.order_id "
                                    "WHERE so.login = ? AND substr(so.created_at, 1, 7) = ? ORDER BY so.order_id DESC", (login, month)):
        view = order_view(conn, order_id)
        if view is None:
            continue
        try:
            card = orders.get_card(conn, order_id)
            state = shop_cart.status(card["stage"])
        except orders.OrderError:
            state = CANCELLED
        out.append(dict(view, id=order_id, status=state, counted=state != CANCELLED))
    live = [o for o in out if o["counted"]]
    price, rec, gain = sum(o["price"] for o in live), sum(o["rec"] for o in live), sum(o["gain"] for o in live)
    from .order_arrive import roots
    one = roots(conn)
    return {"month": month, "orders": out, "count": len({one.get(o["id"], o["id"]) for o in live}), "price": price, "rec": rec, "gain": gain,
            "gain_pct": round(100.0 * gain / rec, 1) if rec else 0.0}


def clients_table(conn, today: str, check: bool = False) -> List[dict]:
    """«B2B → Программы»: every client with a format ticked — its level, bought this month, the progress, the gain of the month; `check`:
    also the level the rule gives this month from the tyres of the month before («Проверить на прошлом месяце», nothing written)."""
    s = settings(conn)
    month = month_of(today)
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    out = []
    for login, sells_, issues, hands in conn.execute("SELECT login, sells, issues, hands FROM b2b_program_client "
                                                    "WHERE sells = 1 OR issues = 1 OR hands = 1 ORDER BY login").fetchall():
        row = {"login": login, "name": names.get(login, login), "sells": bool(sells_), "issues": bool(issues), "hands": bool(hands)}
        row["formats"] = ", ".join(name for key, name, _h in MODELS if row[key])
        if sells_:
            row["progress"] = progress(conn, login, today, s)
            row["month"] = month_orders(conn, login, month)
            if check:
                row["check"] = dict(_computed(conn, login, month, s))
                row["check"]["name"] = tier_info(s, row["check"]["code"])["name"]
                row["check"]["was_name"] = tier_info(s, row["check"].get("was") or s["first"])["name"]
        out.append(row)
    return out


def month_valid(value: str) -> bool:
    return bool(_MONTH.match(str(value or "")))


def today_month() -> str:
    return date.today().isoformat()[:7]
