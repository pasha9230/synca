"""«B2B → Программы (KPI)» (the owner: «ДА, делай» to plans/2026-12-07-b2b-programs-mockup.html, the answers of 2026-12-25): rewards of the
B2B clients, made in the admin panel — a program is a name, on/off (off by default), a period (a calendar month or a quarter), «Кому» (every
B2B client / some levels / some types / chosen clients), the conditions (tyres of the period ≥ N, the sum of the orders ≥ X ₽, the number of
the orders ≥ K; «все условия» or «любое»; optionally only the tyres of some brands / a season), the reward and the way it is given.

- A change of a program is a new version with «Действует с» (the history keeps who / when / было → стало, «Отменить» a version: the one
  before it acts again), as the general ЕЖ of calc_terms. A period is counted by the version in force on its first day: a version that
  begins later in the period acts from the next period.
- «Купил за период» — as b2b_program.counts: the live sales (not reversed) of the client's catalog orders (b2b_program._order_sales:
  priced by «Продаёт» for a client that sells), an order that came in parts is one order (order_arrive.roots), the day of the sale.
- The rewards: «bonus» — ₽ (a fixed sum or % of the sum of the period) to the client's BONUS balance (b2b_kpi_bonus, its own ledger:
  never an income of ДДС, never in b2b_money; the owner 2026-12-25: a bonus given is the expense «Бонусы B2B-клиентам» of the profit on
  the day it is given — finance_split.period_expenses; the office writes off the bonus spent on an order by hand with a comment); «terms» — an extra discount % of the client's price for the next period
  (optionally for some brands; the guard of b2b_program acts always: client_catalog.visible → catalog_terms); «tier» — the level one or
  more steps up for the next month (b2b_program.set_tier, source «kpi»; only a client with «Продаёт», whose level prices it).
- Given by the office by default (the list «выполнили» → «Начислить», «Отказать», «Отменить начисление» — kept with undone_at), or
  automatically on the 1st (a switch of the program, off by default: the hourly tick, once per period).
- «Проверить на прошлом месяце»: who would meet the conditions of the finished period and what it would get; nothing written.

Off — nothing changes anywhere: the prices, the levels, the money (the tests «до = после»). The owner changes and gives, the partner looks."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from . import store, users

PERIODS = {"month": "Календарный месяц", "quarter": "Квартал"}
WHO = {"all": "Все B2B-клиенты", "tiers": "Уровни", "kinds": "Тип клиента", "clients": "Выбранные клиенты"}
CONDS = (("tyres", "Шин за период, от", "шт"), ("sum", "Сумма заказов за период, от", "₽"), ("orders", "Число заказов за период, от", "шт"))
MODES = {"all": "все условия", "any": "любое из условий"}
METHODS = {"bonus": "Бонус ₽ на бонусный баланс клиента", "terms": "Доп. скидка на следующий период", "tier": "Уровень выше на следующий месяц"}
BONUS_KINDS = {"fix": "фиксированная сумма, ₽", "pct": "% от суммы заказов периода"}
ACCRUE = {"office": "Офис подтверждает итог («Начислить»)", "auto": "Автоматически 1-го числа"}
SEASONS = {"": "любой", "summer": "Лето", "winter": "Зима", "all": "Всесезонные"}
STATUS = {"accrued": "Начислено", "refused": "Отказано"}
NAME_MAX = 60
REASON_MAX = 300
COND_MAX = 100_000_000
BONUS_MAX = 1_000_000
PCT_MAX = 30.0
BONUS_PCT_MAX = 30.0
STEPS_MAX = 3
CENT = 0.005
AUTO_KEY = "b2b_kpi_auto:%d:%s"            # app_state: the automatic giving of a program's period ran (once; an undone award stays undone)
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUMBER = re.compile(r"^\d{1,9}(?:[.,]\d{1,2})?$")
_PERIOD = re.compile(r"^(\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))$")


class KpiError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


# ---- the periods -----------------------------------------------------------------------------------------------------------------

def period_of(kind: str, day: str) -> str:
    """The period of `kind` a day is in: «2026-12» (a month) or «2026-Q4» (a quarter)."""
    y, m = int(day[:4]), int(day[5:7])
    return "%04d-Q%d" % (y, (m - 1) // 3 + 1) if kind == "quarter" else "%04d-%02d" % (y, m)


def bounds(period: str) -> Tuple[str, str]:
    """(the first day, the last day) of a period."""
    found = _PERIOD.match(period or "")
    if not found:
        raise KpiError("Период: ГГГГ-ММ или ГГГГ-Q1…Q4.", "period")
    y = int(found.group(1))
    first_m = int(found.group(2)) if found.group(2) else (int(found.group(3)) - 1) * 3 + 1
    last_m = first_m if found.group(2) else first_m + 2
    end = date(y + 1, 1, 1) if last_m == 12 else date(y, last_m + 1, 1)
    return "%04d-%02d-01" % (y, first_m), date.fromordinal(end.toordinal() - 1).isoformat()


def _day_after(day: str) -> str:
    return date.fromordinal(date.fromisoformat(day).toordinal() + 1).isoformat()


def _day_before(day: str) -> str:
    return date.fromordinal(date.fromisoformat(day).toordinal() - 1).isoformat()


def kind_of(period: str) -> str:
    return "quarter" if "Q" in period else "month"


def next_period(period: str) -> str:
    return period_of(kind_of(period), _day_after(bounds(period)[1]))


def prev_period(period: str) -> str:
    return period_of(kind_of(period), _day_before(bounds(period)[0]))


def period_words(period: str) -> str:
    """«12.2026» or «4 кв. 2026»."""
    found = _PERIOD.match(period or "")
    if not found:
        return period or ""
    return "%s кв. %s" % (found.group(3), found.group(1)) if found.group(3) else "%s.%s" % (found.group(2), found.group(1))


def _ru(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if _DAY.match(day or "") else (day or "")


# ---- the programs and their versions ---------------------------------------------------------------------------------------------

def _tiers(conn, day: Optional[str] = None) -> List[dict]:
    """The levels of the version in force on `day` (today by default), from the lowest by their thresholds (b2b_program.settings: the one
    place; never fixed codes — the levels are added and removed with «Действует с»)."""
    from . import b2b_program
    return list(b2b_program.settings(conn, day)["tiers"])


def _versions(conn, program_id: int, with_undone: bool = False) -> List[dict]:
    rows = conn.execute("SELECT id, since, data, at, author, undone_at, undone_by FROM b2b_kpi_version WHERE program_id = ?"
                        + ("" if with_undone else " AND undone_at = ''") + " ORDER BY since, id", (int(program_id),)).fetchall()
    out = []
    for vid, since, raw, at, author, undone_at, undone_by in rows:
        try:
            data = json.loads(raw or "{}")
        except ValueError:
            data = {}
        out.append({"id": vid, "since": since, "data": _normal(data), "at": at, "author": author, "undone_at": undone_at, "undone_by": undone_by})
    return out


def _normal(data: dict) -> dict:
    """A version's data with every key (an old or a broken row never breaks a page)."""
    data = data if isinstance(data, dict) else {}
    who = data.get("who") if isinstance(data.get("who"), dict) else {}
    reward = data.get("reward") if isinstance(data.get("reward"), dict) else {}
    conds = data.get("conds") if isinstance(data.get("conds"), dict) else {}
    return {"name": str(data.get("name") or "Программа"), "on": bool(data.get("on")),
            "period": data.get("period") if data.get("period") in PERIODS else "month",
            "who": {"mode": who.get("mode") if who.get("mode") in WHO else "all", "tiers": list(who.get("tiers") or []),
                    "kinds": list(who.get("kinds") or []), "clients": list(who.get("clients") or [])},
            "conds": {k: (float(conds[k]) if isinstance(conds.get(k), (int, float)) else None) for k, _l, _u in CONDS},
            "mode": data.get("mode") if data.get("mode") in MODES else "all",
            "brands": list(data.get("brands") or []), "season": data.get("season") if data.get("season") in SEASONS else "",
            "reward": {"method": reward.get("method") if reward.get("method") in METHODS else "bonus",
                       "bonus_kind": reward.get("bonus_kind") if reward.get("bonus_kind") in BONUS_KINDS else "fix",
                       "bonus": float(reward.get("bonus") or 0), "pct": float(reward.get("pct") or 0),
                       "pct_brands": list(reward.get("pct_brands") or []), "steps": int(reward.get("steps") or 1)},
            "accrue": data.get("accrue") if data.get("accrue") in ACCRUE else "office"}


def version_at(conn, program_id: int, day: str, versions: Optional[List[dict]] = None) -> Optional[dict]:
    """The version in force on `day`: the latest live one with «Действует с» not after it; None — the program did not act then."""
    live = [v for v in (versions if versions is not None else _versions(conn, program_id)) if not v["undone_at"] and v["since"] <= day]
    return live[-1] if live else None


def programs(conn, today: str) -> List[dict]:
    """Every program: its id, the version in force today (or the first one still to come), the versions (newest first, with «state»)."""
    out = []
    for pid, created_at, created_by in conn.execute("SELECT id, created_at, created_by FROM b2b_kpi_program ORDER BY id").fetchall():
        versions = _versions(conn, pid, with_undone=True)
        live = [v for v in versions if not v["undone_at"]]
        current = version_at(conn, pid, today, live)
        future = [v for v in live if v["since"] > today]
        shown = current or (future[0] if future else None)
        if shown is None:
            continue                                         # every version undone: nothing to show
        states = []
        for v in sorted(versions, key=lambda v: v["id"], reverse=True):
            state = "undone" if v["undone_at"] else "future" if v["since"] > today else "current" if current and v["id"] == current["id"] else "old"
            states.append(dict(v, state=state))
        out.append({"id": pid, "created_at": created_at, "created_by": created_by, "version": shown, "data": shown["data"],
                    "acts": bool(current and current["data"]["on"]), "versions": states, "future": future})
    return out


def program(conn, program_id: int, today: str) -> Optional[dict]:
    return next((p for p in programs(conn, today) if p["id"] == int(program_id)), None)


def any_on(conn, today: str) -> bool:
    """Some program acts today (the client's cabinet shows its block only then)."""
    return any(p["acts"] for p in programs(conn, today))


# ---- the form ---------------------------------------------------------------------------------------------------------------------

def _num(value, field: str, low: float, high: float, text: str, whole: bool = False) -> Optional[float]:
    raw = str(value or "").strip().replace(" ", "").replace("\u00a0", "")
    if not raw:
        return None
    if not _NUMBER.match(raw):
        raise KpiError(text, field)
    number = float(raw.replace(",", "."))
    if not low <= number <= high or (whole and number != int(number)):
        raise KpiError(text, field)
    return int(number) if whole else number


def _list(form, key: str) -> List[str]:
    getter = getattr(form, "getlist", None)
    got = getter(key) if getter else (form.get(key) or [])
    if isinstance(got, str):
        got = [got]
    return sorted({str(x).strip() for x in got if str(x).strip()})


def clean(conn, form) -> dict:
    """The program typed in its form, checked; raises KpiError (the field it is about)."""
    name = " ".join(str(form.get("name") or "").split())[:NAME_MAX]
    if not name:
        raise KpiError("Название программы: напишите, например «Объём месяца».", "name")
    period = str(form.get("period") or "month")
    if period not in PERIODS:
        raise KpiError("Период: месяц или квартал.", "period")
    mode = str(form.get("who") or "all")
    if mode not in WHO:
        raise KpiError("«Кому»: выберите из списка.", "who")
    codes = {t["code"] for t in _tiers(conn)}
    who = {"mode": mode, "tiers": [c for c in _list(form, "tiers") if c in codes], "kinds": [], "clients": []}
    from . import b2b_clients
    who["kinds"] = [k for k in _list(form, "kinds") if k in b2b_clients.KINDS]
    who["clients"] = [users.normalize(c) for c in _list(form, "clients") if b2b_clients.is_client(conn, c)]
    need = {"tiers": ("tiers", "Отметьте хотя бы один уровень."), "kinds": ("kinds", "Отметьте хотя бы один тип клиента."),
            "clients": ("clients", "Отметьте хотя бы одного клиента.")}
    if mode in need and not who[need[mode][0]]:
        raise KpiError(need[mode][1], "who")
    conds = {"tyres": _num(form.get("c_tyres"), "c_tyres", 1, COND_MAX, "Шин за период: целое число от 1.", whole=True),
             "sum": _num(form.get("c_sum"), "c_sum", 1, COND_MAX, "Сумма заказов: число рублей больше 0."),
             "orders": _num(form.get("c_orders"), "c_orders", 1, COND_MAX, "Число заказов: целое число от 1.", whole=True)}
    if all(v is None for v in conds.values()):
        raise KpiError("Условие: заполните хотя бы одно — шин, сумма или число заказов.", "c_tyres")
    cmode = str(form.get("mode") or "all")
    if cmode not in MODES:
        raise KpiError("Условия: «все» или «любое».", "mode")
    season = str(form.get("season") or "")
    if season not in SEASONS:
        raise KpiError("Сезон: выберите из списка.", "season")
    method = str(form.get("method") or "")
    if method not in METHODS:
        raise KpiError("Награда: выберите способ.", "method")
    reward = {"method": method, "bonus_kind": "fix", "bonus": 0.0, "pct": 0.0, "pct_brands": [], "steps": 1}
    if method == "bonus":
        reward["bonus_kind"] = str(form.get("bonus_kind") or "fix")
        if reward["bonus_kind"] not in BONUS_KINDS:
            raise KpiError("Бонус: сумма или процент.", "bonus_kind")
        if reward["bonus_kind"] == "fix":
            got = _num(form.get("bonus"), "bonus", 1, BONUS_MAX, "Бонус: сумма рублей больше 0.")
        else:
            got = _num(form.get("bonus"), "bonus", 0.01, BONUS_PCT_MAX, "Бонус: процент больше 0 и не больше %g." % BONUS_PCT_MAX)
        if got is None:
            raise KpiError("Бонус: укажите сумму или процент.", "bonus")
        reward["bonus"] = float(got)
    elif method == "terms":
        got = _num(form.get("pct"), "pct", 0.01, PCT_MAX, "Доп. скидка: процент больше 0 и не больше %g." % PCT_MAX)
        if got is None:
            raise KpiError("Доп. скидка: укажите процент.", "pct")
        reward["pct"] = float(got)
        reward["pct_brands"] = _list(form, "pct_brands")
    else:
        steps = _num(form.get("steps") or "1", "steps", 1, STEPS_MAX, "Уровень выше: на 1–%d ступени." % STEPS_MAX, whole=True)
        reward["steps"] = int(steps or 1)
    accrue = str(form.get("accrue") or "office")
    if accrue not in ACCRUE:
        raise KpiError("Как начисляется: выберите из списка.", "accrue")
    return {"name": name, "on": form.get("on") == "1", "period": period, "who": who, "conds": conds, "mode": cmode,
            "brands": _list(form, "brands"), "season": season, "reward": reward, "accrue": accrue}


def _since(value, today: str) -> str:
    day = str(value or "").strip()
    if not _DAY.match(day):
        raise KpiError("«Действует с»: дата ГГГГ-ММ-ДД.", "since")
    try:
        date.fromisoformat(day)
    except ValueError:
        raise KpiError("«Действует с»: такой даты нет.", "since") from None
    return day


def create(conn, form, today: str, now: str, author: str) -> int:
    """A new program (its first version). Returns its id. The journal: b2b_kpi_version."""
    data = clean(conn, form)
    since = _since(form.get("since") or bounds(period_of(data["period"], today))[0], today)
    cur = conn.execute("INSERT INTO b2b_kpi_program (created_at, created_by) VALUES (?, ?)", (now, author))
    pid = int(cur.lastrowid)
    conn.execute("INSERT INTO b2b_kpi_version (program_id, since, data, at, author) VALUES (?, ?, ?, ?, ?)",
                 (pid, since, json.dumps(data, ensure_ascii=False, sort_keys=True), now, author))
    store.write_audit(conn, now, author, "b2b_kpi_version", {"program": pid, "name": data["name"], "since": since, "was": None, "now": data})
    return pid


def save(conn, program_id: int, form, today: str, now: str, author: str) -> bool:
    """A change of a program: a new version from «Действует с» (by default the first day of the next period: the current one goes on by
    the version of its start). False: nothing changed (the same data from the same day)."""
    found = program(conn, program_id, today)
    if found is None:
        raise KpiError("Такой программы нет: обновите страницу.")
    data = clean(conn, form)
    since = _since(form.get("since") or bounds(next_period(period_of(data["period"], today)))[0], today)
    was = version_at(conn, program_id, since) or found["version"]
    if was["data"] == data and was["since"] == since:
        return False
    if was["data"] == data and version_at(conn, program_id, since) is not None:
        return False                                          # the same rules already act from that day
    conn.execute("INSERT INTO b2b_kpi_version (program_id, since, data, at, author) VALUES (?, ?, ?, ?, ?)",
                 (int(program_id), since, json.dumps(data, ensure_ascii=False, sort_keys=True), now, author))
    store.write_audit(conn, now, author, "b2b_kpi_version", {"program": int(program_id), "name": data["name"], "since": since,
                                                             "was": was["data"], "now": data})
    return True


def undo_version(conn, program_id: int, version_id: int, now: str, author: str) -> dict:
    """«Отменить» a version: it stays in the history, marked; the one before it acts again. The only live version is never undone (switch
    the program off instead). The awards given stay (each keeps its version)."""
    versions = _versions(conn, program_id, with_undone=True)
    found = next((v for v in versions if v["id"] == int(version_id)), None)
    if found is None or found["undone_at"]:
        raise KpiError("Такой версии нет или она уже отменена: обновите страницу.")
    if sum(1 for v in versions if not v["undone_at"]) < 2:
        raise KpiError("Это единственная версия программы: чтобы её остановить, выключите программу и сохраните.")
    conn.execute("UPDATE b2b_kpi_version SET undone_at = ?, undone_by = ? WHERE id = ?", (now, author, int(version_id)))
    store.write_audit(conn, now, author, "b2b_kpi_version_undo", {"program": int(program_id), "version": int(version_id),
                                                                  "name": found["data"]["name"], "since": found["since"]})
    return found


# ---- who takes part, what it bought ---------------------------------------------------------------------------------------------

def clients(conn, with_deleted: bool = False) -> List[dict]:
    """The B2B clients of now: a client deleted from the list («Пользователи → Удалить») takes part in nothing more (the owner 2026-12-25);
    `with_deleted` — every one, for the names of the past (the awards given)."""
    from .users_admin import deleted_logins
    gone = frozenset() if with_deleted else deleted_logins(conn)
    return [c for c in _every_client(conn) if c["login"] not in gone]


def _every_client(conn) -> List[dict]:
    """Every B2B client (a user with the role «client»): login, name, kind."""
    kinds = dict(conn.execute("SELECT login, kind FROM b2b_client"))
    people = frozenset(r[0] for r in conn.execute("SELECT login FROM b2b_member"))     # a person of a company (b2b_groups): no client of its own
    return [{"login": u["login"], "name": u["display_name"] or u["login"], "kind": kinds.get(u["login"], "")}
            for u in users.list_users(conn) if u["role"] == "client" and u["login"] not in people]


def _level(conn, login: str, month: str) -> str:
    from . import b2b_program
    return b2b_program.tier_of(conn, login, month)["code"]


def eligible(conn, data: dict, period: str, people: Optional[List[dict]] = None) -> List[dict]:
    """The clients the program is for in the period: all, by the level of the period's first month, by the type or chosen."""
    people = clients(conn) if people is None else people
    who = data["who"]
    if who["mode"] == "all":
        return people
    if who["mode"] == "kinds":
        return [c for c in people if c["kind"] in who["kinds"]]
    if who["mode"] == "clients":
        return [c for c in people if c["login"] in who["clients"]]
    month = bounds(period)[0][:7]
    return [c for c in people if _level(conn, c["login"], month) in who["tiers"]]


def facts(conn, login: str, start: str, end: str, brands=(), season: str = "") -> dict:
    """{"tyres", "sum", "orders"} the client bought between the days (both included): the live sales of its catalog orders as
    b2b_program.counts takes them (one rule), the sum of the sales; `brands` (bare keys) / `season`: only such tyres count."""
    from . import b2b_program
    from .order_arrive import roots
    from .panel.client_catalog import bare_brand
    wanted = {str(b).casefold() for b in brands if b}
    one = roots(conn)
    grouped: Dict[int, List[int]] = {}
    for order_id, sales in b2b_program._order_sales(conn, login).items():
        grouped.setdefault(one.get(order_id, order_id), []).extend(sales)
    tyres, total, count = 0, Decimal(0), 0
    for ids in grouped.values():
        got = 0
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for pieces, sale_total, brand_key, season_ in conn.execute(
                    "SELECT pieces, sale_total, brand_key, season FROM sale WHERE reversed_at IS NULL AND day BETWEEN ? AND ? AND id IN (%s)"
                    % ",".join("?" * len(chunk)), [start, end] + chunk):
                if wanted and bare_brand(brand_key) not in wanted:
                    continue
                if season and season_ != season:
                    continue
                got += int(pieces or 0)
                total += Decimal(str(sale_total or 0))
        if got > 0:
            count += 1
            tyres += got
    return {"tyres": tyres, "sum": float(round(total, 2)), "orders": count}


def met(data: dict, got: dict) -> bool:
    """The conditions of the program reached: all of them or any (the conditions not filled do not count)."""
    checks = [got[k] + CENT >= v for k, v in data["conds"].items() if v is not None]
    if not checks:
        return False
    return all(checks) if data["mode"] == "all" else any(checks)


def bars(data: dict, got: dict) -> List[dict]:
    """The progress of each condition: {"key", "label", "unit", "need", "got", "left", "pct"}."""
    out = []
    for key, label, unit in CONDS:
        need = data["conds"].get(key)
        if need is None:
            continue
        have = got[key]
        out.append({"key": key, "label": label, "unit": unit, "need": need, "got": have, "left": max(0.0, need - have),
                    "pct": min(100, int(100 * have / need)) if need else 100, "done": have + CENT >= need})
    return out


def reward_of(conn, data: dict, got: dict, login: str, period: str) -> dict:
    """What the client gets for the period (nothing written): {"method", "amount" (₽ of a bonus), "pct", "brands", "valid" ((from, to)
    of a discount), "tier" (the level of the next month), "month", "words", "skip" (why nothing: a level pinned, no «Продаёт», 0 ₽)}."""
    from . import b2b_program
    r = data["reward"]
    out = {"method": r["method"], "amount": 0.0, "pct": 0.0, "brands": [], "valid": None, "tier": "", "month": "", "words": "", "skip": ""}
    after = _day_after(bounds(period)[1])
    if r["method"] == "bonus":
        amount = r["bonus"] if r["bonus_kind"] == "fix" else float(round(Decimal(str(got["sum"])) * Decimal(str(r["bonus"])) / 100, 2))
        out["amount"] = round(amount, 2)
        out["words"] = "бонус %s ₽ на бонусный баланс" % _rub(amount)
        if amount <= CENT:
            out["skip"] = "сумма бонуса 0 ₽"
    elif r["method"] == "terms":
        nxt = period_of(data["period"], after)
        out.update(pct=r["pct"], brands=list(r["pct_brands"]), valid=bounds(nxt))
        out["words"] = "доп. скидка %s %% %s, %s–%s" % (_pct(r["pct"]), ("на бренды: " + ", ".join(b.upper() for b in r["pct_brands"]))
                                                       if r["pct_brands"] else "на все шины", _ru(out["valid"][0]), _ru(out["valid"][1]))
    else:
        month = after[:7]
        out["month"] = month
        tiers = _tiers(conn, month + "-01")          # «на ступень выше»: the next level by the thresholds of the version of the 1st of the month
        codes = [t["code"] for t in tiers]
        if not b2b_program.models(conn, login)["sells"]:
            out["skip"] = "уровень действует только у клиента «Продаёт»"
        elif b2b_program.pin_of(conn, login) is not None:
            out["skip"] = "уровень клиента закреплён"
        base = _level(conn, login, month)
        at = codes.index(base) if base in codes else 0
        target = codes[min(len(codes) - 1, at + r["steps"])]
        out["tier"] = target
        names = {t["code"]: t["name"] for t in tiers}
        out["words"] = "уровень «%s» на %s.%s" % (names.get(target, target), month[5:7], month[:4])
        if target == base and not out["skip"]:
            out["skip"] = "уже высший уровень"
    return out


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    """The journal inside a write transaction (store.write_audit commits: the check and the write would part)."""
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?, ?, ?, ?)",
                 (now, store.actor(author), action, json.dumps(detail, ensure_ascii=False)))


def _locked(work):
    """`work()` under one write lock (BEGIN IMMEDIATE, as b2b_money): a second press or a second tab waits and then sees what the first
    wrote — the bonus balance never goes below 0, an award is never given twice; a decision already written — a clear refusal, not 500."""
    from . import b2b_money, b2b_program

    def run(conn, *args, **kwargs):
        b2b_money._begin(conn)
        try:
            got = work(conn, *args, **kwargs)
        except (b2b_money.MoneyError, b2b_program.ProgramError) as exc:
            conn.rollback()
            raise KpiError(str(exc), getattr(exc, "field", "")) from exc
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise KpiError("Решение по этому клиенту за период уже записано (второе нажатие или другая вкладка): обновите страницу.") from exc
        except Exception:
            conn.rollback()
            raise
        conn.commit()
        return got
    run.__doc__ = work.__doc__
    return run


def _check_open(conn, day: str, what: str, today: str = "") -> None:
    """A closed period («Раздел прибыли → Закрыть период») never changes: a bonus given, written off or undone on its day is refused."""
    from . import finance
    text = finance.closed_text(conn, day, what, (today or day)[:10] or None, "")
    if text:
        raise KpiError(text)


def _rub(value) -> str:
    return ("{:,.2f}".format(float(value)).replace(",", " ").rstrip("0").rstrip("."))


def _pct(value) -> str:
    return ("%g" % float(value)).replace(".", ",")


# ---- the period's list: «выполнили» → «Начислить» ------------------------------------------------------------------------------

def _award_of(conn, program_id: int, period: str, login: str) -> Optional[dict]:
    row = conn.execute("SELECT id FROM b2b_kpi_award WHERE program_id = ? AND period = ? AND login = ? AND undone_at = ''",
                       (int(program_id), period, login)).fetchone()
    return award(conn, row[0]) if row else None


def award(conn, award_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, program_id, version_id, period, login, status, method, amount, pct, brands, valid_from, valid_to, tier, "
                       "month, facts, reason, at, author, undone_at, undone_by, undo_reason, tier_was FROM b2b_kpi_award WHERE id = ?",
                       (int(award_id),)).fetchone()
    if row is None:
        return None
    keys = ("id", "program_id", "version_id", "period", "login", "status", "method", "amount", "pct", "brands", "valid_from", "valid_to",
            "tier", "month", "facts", "reason", "at", "author", "undone_at", "undone_by", "undo_reason", "tier_was")
    out = dict(zip(keys, row))
    for key in ("brands", "facts", "tier_was"):
        try:
            out[key] = json.loads(out[key]) if out[key] else ([] if key == "brands" else None)
        except ValueError:
            out[key] = [] if key == "brands" else None
    return out


def results(conn, program_id: int, period: str, people: Optional[List[dict]] = None) -> dict:
    """The period of a program: the version of its first day and every client it is for — the facts, met or not, the reward, the award
    written (if any). {"version", "period", "rows", "finished"}; no version on the first day — rows empty."""
    start, end = bounds(period)
    version = version_at(conn, program_id, start)
    if version is None:
        return {"version": None, "period": period, "rows": [], "start": start, "end": end}
    data = version["data"]
    rows = []
    for c in eligible(conn, data, period, people):
        got = facts(conn, c["login"], start, end, data["brands"], data["season"])
        ok = met(data, got)
        rows.append(dict(c, facts=got, met=ok, bars=bars(data, got), reward=reward_of(conn, data, got, c["login"], period) if ok else None,
                         award=_award_of(conn, program_id, period, c["login"])))
    rows.sort(key=lambda r: (not r["met"], r["name"].casefold()))
    return {"version": version, "period": period, "rows": rows, "start": start, "end": end}


def _finished(period: str, today: str) -> bool:
    return bounds(period)[1] < today[:10]


@_locked
def give(conn, program_id: int, period: str, logins, today: str, now: str, author: str) -> List[str]:
    """«Начислить» (the office) for the chosen clients of a finished period that met the conditions and have no award yet: the bonus to
    the bonus balance, the discount of the next period, the level of the next month. Returns the logins given."""
    period = str(period or "")
    bounds(period)
    if not _finished(period, today):
        raise KpiError("Период ещё не закончился: начислить можно после его последнего дня.")
    wanted = {users.normalize(x) for x in logins if str(x).strip()}
    if not wanted:
        raise KpiError("Отметьте клиентов, которым начислить.")
    got = results(conn, program_id, period)
    if got["version"] is None:
        raise KpiError("Программа в этом периоде не действовала.")
    if not got["version"]["data"]["on"]:
        raise KpiError("Программа в этом периоде была выключена.")
    if got["version"]["data"]["reward"]["method"] == "bonus":     # the expense «Бонусы B2B-клиентам» lands on today: not in a closed period
        _check_open(conn, today[:10], "начисление бонуса KPI", today)
    done = []
    for row in got["rows"]:
        if row["login"] not in wanted or not row["met"] or row["award"] is not None or row["reward"]["skip"]:
            continue
        _write(conn, program_id, got["version"], period, row, today, now, author)
        done.append(row["login"])
    return done


def _write(conn, program_id: int, version: dict, period: str, row: dict, today: str, now: str, author: str) -> int:
    from . import b2b_program
    r = row["reward"]
    tier_was = None
    month = r["month"]
    if r["method"] == "tier":
        month = max(month, today[:7])                            # given late: the level acts from this month, never back in time
        stored = conn.execute("SELECT tier, count, orders, source, reason, at, author FROM b2b_program_month WHERE login = ? AND month = ? "
                              "AND kind = 'bought'", (row["login"], month)).fetchone()
        tier_was = list(stored) if stored else []
    valid = r["valid"]
    if valid is not None and valid[0] < today[:10]:
        valid = (today[:10], valid[1])                           # given late: the discount acts from today to the end of its period
    cur = conn.execute(
        "INSERT INTO b2b_kpi_award (program_id, version_id, period, login, status, method, amount, pct, brands, valid_from, valid_to, tier, "
        "month, facts, reason, at, author, tier_was) VALUES (?, ?, ?, ?, 'accrued', ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)",
        (int(program_id), version["id"], period, row["login"], r["method"], r["amount"], r["pct"], json.dumps(r["brands"]),
         valid[0] if valid else "", valid[1] if valid else "", r["tier"], month, json.dumps(row["facts"]), now, author,
         json.dumps(tier_was) if tier_was is not None else ""))
    aid = int(cur.lastrowid)
    name = version["data"]["name"]
    if r["method"] == "bonus":
        conn.execute("INSERT INTO b2b_kpi_bonus (login, kind, amount, award_id, comment, day, at, author) VALUES (?, 'award', ?, ?, ?, ?, ?, ?)",
                     (row["login"], r["amount"], aid, "программа «%s», %s" % (name, period_words(period)), today[:10], now, author))
    elif r["method"] == "tier":
        b2b_program.set_tier(conn, row["login"], r["tier"], "программа KPI «%s» за %s" % (name, period_words(period)), month, now, author,
                             source="kpi")
    _audit(conn, now, author, "b2b_kpi_award", {"login": row["login"], "program": int(program_id), "name": name, "period": period,
                                                           "words": r["words"], "facts": row["facts"]})
    return aid


def refuse(conn, program_id: int, period: str, login: str, reason, today: str, now: str, author: str) -> None:
    """«Отказать» (the office): the client met the conditions, but the reward is not given; a reason is needed. «Отменить» brings it back
    to the list."""
    login = users.normalize(login)
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise KpiError("Напишите причину отказа: она попадёт в журнал.", "reason")
    bounds(period)
    if _award_of(conn, program_id, period, login) is not None:
        raise KpiError("По этому клиенту за период уже есть решение: обновите страницу.")
    version = version_at(conn, program_id, bounds(period)[0])
    if version is None:
        raise KpiError("Программа в этом периоде не действовала.")
    conn.execute("INSERT INTO b2b_kpi_award (program_id, version_id, period, login, status, method, reason, at, author) "
                 "VALUES (?, ?, ?, ?, 'refused', ?, ?, ?, ?)",
                 (int(program_id), version["id"], period, login, version["data"]["reward"]["method"], reason, now, author))
    store.write_audit(conn, now, author, "b2b_kpi_refuse", {"login": login, "program": int(program_id), "name": version["data"]["name"],
                                                            "period": period, "reason": reason})


@_locked
def undo_award(conn, award_id: int, reason, now: str, author: str) -> dict:
    """«Отменить начисление» (or a refusal): the row stays, marked undone. A bonus leaves the bonus balance (refused while the balance
    would go below 0: undo the write-offs first); a discount stops; a level goes back to what the month had before (only while it is still
    the level the program set)."""
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise KpiError("Напишите причину отмены: она попадёт в журнал.", "reason")
    found = award(conn, award_id)
    if found is None or found["undone_at"]:
        raise KpiError("Такого начисления нет или оно уже отменено: обновите страницу.")
    if found["status"] == "accrued" and found["method"] == "bonus":   # its expense is on the day it was given: a closed period never changes
        given = conn.execute("SELECT day FROM b2b_kpi_bonus WHERE award_id = ? AND kind = 'award' AND undone_at = ''", (int(award_id),)).fetchone()
        if given:
            _check_open(conn, given[0], "отмена начисления бонуса KPI", now)
    if found["status"] == "accrued" and found["method"] == "bonus" and float(found["amount"]) > bonus_balance(conn, found["login"]) + CENT:
        raise KpiError("Бонус уже списан: на бонусном балансе %s ₽. Сначала отмените списание." % _rub(bonus_balance(conn, found["login"])))
    conn.execute("UPDATE b2b_kpi_award SET undone_at = ?, undone_by = ?, undo_reason = ? WHERE id = ?", (now, author, reason, int(award_id)))
    if found["status"] == "accrued" and found["method"] == "bonus":
        conn.execute("UPDATE b2b_kpi_bonus SET undone_at = ?, undone_by = ?, undo_reason = ? WHERE award_id = ? AND undone_at = ''",
                     (now, author, reason, int(award_id)))
    if found["status"] == "accrued" and found["method"] == "tier":
        row = conn.execute("SELECT tier, source FROM b2b_program_month WHERE login = ? AND month = ? AND kind = 'bought'",
                           (found["login"], found["month"])).fetchone()
        if row and row[0] == found["tier"] and row[1] == "kpi":
            was = found["tier_was"] or []
            if was:
                conn.execute("UPDATE b2b_program_month SET tier = ?, count = ?, orders = ?, source = ?, reason = ?, at = ?, author = ? "
                             "WHERE login = ? AND month = ? AND kind = 'bought'", tuple(was) + (found["login"], found["month"]))
            else:                                               # the month had no row: the rule gives it again
                conn.execute("DELETE FROM b2b_program_month WHERE login = ? AND month = ? AND kind = 'bought' AND source = 'kpi'",
                             (found["login"], found["month"]))
    _audit(conn, now, author, "b2b_kpi_award_undo", {"login": found["login"], "program": found["program_id"], "period": found["period"],
                                                                "status": found["status"], "method": found["method"],
                                                                "amount": found["amount"], "reason": reason})
    return found


def awards(conn, login: str = "", program_id: Optional[int] = None, limit: int = 200) -> List[dict]:
    where, args = [], []
    if login:
        where.append("login = ?")
        args.append(users.normalize(login))
    if program_id is not None:
        where.append("program_id = ?")
        args.append(int(program_id))
    ids = conn.execute("SELECT id FROM b2b_kpi_award" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?",
                       args + [limit]).fetchall()
    return [award(conn, r[0]) for r in ids]


def auto_give(conn, today: str, now: str) -> List[Tuple[int, str, List[str]]]:
    """The hourly tick: a program given automatically (by the version of the period's first day) gets its period that ended last given —
    once (app_state): an award undone or refused by the office is never given again. Returns (program, period, logins)."""
    out = []
    for pid in [r[0] for r in conn.execute("SELECT id FROM b2b_kpi_program ORDER BY id")]:
        versions = _versions(conn, pid)
        if not versions:
            continue
        kinds = {v["data"]["period"] for v in versions}
        for kind in sorted(kinds):
            period = prev_period(period_of(kind, today))
            version = version_at(conn, pid, bounds(period)[0], versions)
            if version is None or version["data"]["period"] != kind or not version["data"]["on"] or version["data"]["accrue"] != "auto":
                continue
            key = AUTO_KEY % (pid, period)
            if store.get_state(conn, key):
                continue
            got = results(conn, pid, period)
            logins = [r["login"] for r in got["rows"] if r["met"] and r["award"] is None and not r["reward"]["skip"]]
            done = give(conn, pid, period, logins, today, now, "system") if logins else []
            store.set_state(conn, key, now)
            conn.commit()
            out.append((pid, period, done))
    return out


# ---- the bonus balance -----------------------------------------------------------------------------------------------------------

EXPENSE_ARTICLE = "Бонусы B2B-клиентам"      # finance_split.period_expenses: the expense of the profit (the owner 2026-12-25)


def bonus_by_day(conn, start: str, end: str) -> Dict[str, float]:
    """Day → the bonuses given (live awards) that day: the expense «Бонусы B2B-клиентам» of «Раздел прибыли» and «Дашборд»."""
    return {r[0]: round(float(r[1]) + 0.0, 2) for r in conn.execute(
        "SELECT day, SUM(amount) FROM b2b_kpi_bonus WHERE kind = 'award' AND undone_at = '' AND day BETWEEN ? AND ? GROUP BY day", (start, end))}


def bonus_balance(conn, login: str) -> float:
    row = conn.execute("SELECT COALESCE(SUM(CASE kind WHEN 'award' THEN amount ELSE -amount END), 0) FROM b2b_kpi_bonus WHERE login = ? "
                       "AND undone_at = ''", (users.normalize(login),)).fetchone()
    return round(float(row[0]) + 0.0, 2)


def bonus_balances(conn) -> Dict[str, float]:
    return {r[0]: round(float(r[1]) + 0.0, 2) for r in conn.execute(
        "SELECT login, SUM(CASE kind WHEN 'award' THEN amount ELSE -amount END) FROM b2b_kpi_bonus WHERE undone_at = '' GROUP BY login")
        if abs(float(r[1])) > CENT}


def bonus_entries(conn, login: str, limit: int = 100) -> List[dict]:
    rows = conn.execute("SELECT id, kind, amount, award_id, order_id, comment, day, at, author, undone_at, undone_by, undo_reason FROM b2b_kpi_bonus "
                        "WHERE login = ? ORDER BY id DESC LIMIT ?", (users.normalize(login), limit)).fetchall()
    keys = ("id", "kind", "amount", "award_id", "order_id", "comment", "day", "at", "author", "undone_at", "undone_by", "undo_reason")
    return [dict(zip(keys, r), word="Начислен бонус" if r[1] == "award" else "Списан бонус") for r in rows]


@_locked
def writeoff(conn, login: str, form, today: str, now: str, author: str) -> float:
    """«Списать бонус» (the office) into an order of the client's catalog: the bonus pays the order on this sum (b2b_money «bonus_pay»:
    «Ждут оплаты», the debt and the limit count it; not in ДДС, not in the balance) and leaves the bonus balance. Never more than the bonus
    balance nor than what is left to pay; a closed day is refused. The bonus was counted in the profit once, when it was given (the
    expense «Бонусы B2B-клиентам»): the write-off adds no expense. Check and write under one lock: a double press never takes the bonus
    balance below 0."""
    from . import b2b_money
    login = users.normalize(login)
    raw = str(form.get("amount") or "").strip().replace(" ", "").replace("\u00a0", "")
    if not _NUMBER.match(raw) or float(raw.replace(",", ".")) <= 0:
        raise KpiError("Сумма: число рублей больше 0.", "amount")
    amount = round(float(raw.replace(",", ".")), 2)
    order = str(form.get("order") or "").strip().lstrip("№").strip()
    if not order.isdigit():
        raise KpiError("Номер заказа: бонус оплачивает заказ клиента — укажите его №.", "order")
    comment = " ".join(str(form.get("comment") or "").split())[:REASON_MAX] or "оплата бонусом KPI"
    if amount > bonus_balance(conn, login) + CENT:
        raise KpiError("На бонусном балансе меньше: %s ₽." % _rub(bonus_balance(conn, login)), "amount")
    day = today[:10]
    _check_open(conn, day, "списание бонуса KPI", today)
    money_id, order_id = b2b_money.bonus_pay(conn, login, int(order), amount, day, comment, now, author)
    conn.execute("INSERT INTO b2b_kpi_bonus (login, kind, amount, order_id, comment, day, at, author, money_id) "
                 "VALUES (?, 'writeoff', ?, ?, ?, ?, ?, ?, ?)", (login, amount, order_id, comment, day, now, author, money_id))
    _audit(conn, now, author, "b2b_kpi_writeoff", {"login": login, "amount": amount, "order": order_id, "comment": comment})
    return amount


@_locked
def undo_writeoff(conn, login: str, entry_id: int, reason, now: str, author: str) -> None:
    """«Отменить списание»: the payment of the order by the bonus is undone with it (b2b_money.undo — its return of an overpayment too) and
    the bonus comes back to the bonus balance; the rows stay, marked undone. A closed day is refused."""
    from . import b2b_money
    login = users.normalize(login)
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise KpiError("Напишите причину отмены: она попадёт в журнал.", "reason")
    row = conn.execute("SELECT amount, order_id, day, money_id FROM b2b_kpi_bonus WHERE id = ? AND login = ? AND kind = 'writeoff' "
                       "AND undone_at = ''", (int(entry_id), login)).fetchone()
    if row is None:
        raise KpiError("Такого списания нет или оно уже отменено: обновите страницу.")
    _check_open(conn, row[2], "отмена списания бонуса KPI", now)
    if row[3] is not None and conn.execute("SELECT 1 FROM b2b_money WHERE id = ? AND undone_at = ''", (row[3],)).fetchone():
        b2b_money.undo(conn, login, row[3], reason, now, author, bonus=True)
    conn.execute("UPDATE b2b_kpi_bonus SET undone_at = ?, undone_by = ?, undo_reason = ? WHERE id = ?", (now, author, reason, int(entry_id)))
    _audit(conn, now, author, "b2b_kpi_writeoff_undo", {"login": login, "amount": row[0], "order": row[1], "reason": reason})


def return_bonus(conn, money_id: int, amount: float, now: str, author: str) -> None:
    """b2b_money._bonus_back (in its transaction): an order paid by the bonus is cancelled or paid over — `amount` of its payment «bonus_pay»
    comes back to the bonus balance: the payment and its write-off are undone (the rows stay); a part kept pays the order on, as a new
    payment and write-off of the rest."""
    from . import b2b_money
    why = "заказ отменён или переплачен — бонус вернулся на бонусный баланс"
    pay = conn.execute("SELECT login, amount, order_id, day, comment FROM b2b_money WHERE id = ? AND kind = 'bonus_pay' AND undone_at = ''",
                       (int(money_id),)).fetchone()
    if pay is None:
        return
    login, paid, order_id, day, comment = pay
    conn.execute("UPDATE b2b_money SET undone_at = ?, undone_by = ? WHERE id = ?", (now, author, int(money_id)))
    w = conn.execute("SELECT id, comment FROM b2b_kpi_bonus WHERE money_id = ? AND kind = 'writeoff' AND undone_at = ''", (int(money_id),)).fetchone()
    if w is not None:
        conn.execute("UPDATE b2b_kpi_bonus SET undone_at = ?, undone_by = ?, undo_reason = ? WHERE id = ?", (now, author, why, w[0]))
    rest = round(float(paid) - float(amount), 2)
    if rest > CENT:
        entry = b2b_money._add(conn, login, "bonus_pay", rest, order_id, day, comment, now, author)
        conn.execute("INSERT INTO b2b_kpi_bonus (login, kind, amount, order_id, comment, day, at, author, money_id) "
                     "VALUES (?, 'writeoff', ?, ?, ?, ?, ?, ?, ?)", (login, rest, order_id, w[1] if w else comment, day, now, author, entry))
    _audit(conn, now, author, "b2b_kpi_writeoff_undo", {"login": login, "amount": round(float(amount), 2), "order": order_id, "reason": why})


# ---- the discount of the next period in the client's catalog -----------------------------------------------------------------------

class Terms:
    """The extra discounts the client has today (awards «terms»): the price of a position − the biggest discount that fits its brand, up
    to tens, never below the floor of b2b_program (the purchase and the guard of our earning)."""

    def __init__(self, conn, login: str, day: str, rows: List[Tuple[float, frozenset]], pricer=None):
        from . import b2b_program
        self.rows = rows
        if pricer is None:
            s = b2b_program.settings(conn)
            pricer = b2b_program.Pricer(pct=0.0, guard_pct=float(s["guard_pct"]), day=day[:10], tier="", _conn=conn)
        self.pricer = pricer

    def pct_for(self, brand: str) -> float:
        return max([pct for pct, brands in self.rows if not brands or brand in brands] or [0.0])

    def price(self, offer, brand: str, price: int) -> int:
        from . import b2b_program
        pct = self.pct_for(brand)
        mim = float(getattr(offer, "base_price", 0) or 0)
        if pct <= 0 or mim <= 0 or not price:
            return price
        cut = b2b_program._up_to_tens(Decimal(str(price)) * (Decimal(1) - Decimal(str(pct)) / Decimal(100)))
        floor = b2b_program.floor_of(mim, self.pricer.earn_pct(offer), self.pricer.guard_pct)
        return min(int(price), max(cut, floor))


def active_terms(conn, login: str, day: str) -> List[Tuple[float, frozenset]]:
    rows = conn.execute("SELECT pct, brands FROM b2b_kpi_award WHERE login = ? AND method = 'terms' AND status = 'accrued' AND undone_at = '' "
                        "AND valid_from <= ? AND valid_to >= ?", (users.normalize(login), day[:10], day[:10])).fetchall()
    out = []
    for pct, raw in rows:
        try:
            brands = frozenset(str(b).casefold() for b in json.loads(raw or "[]"))
        except ValueError:
            brands = frozenset()
        if float(pct or 0) > 0:
            out.append((float(pct), brands))
    return out


def catalog_terms(conn, login: str, day: str, pricer=None) -> Optional[Terms]:
    """client_catalog.visible: the extra discounts of the client today, or None (none: the prices as before, byte for byte)."""
    try:
        rows = active_terms(conn, login, day)
    except Exception:                                        # noqa: BLE001 - a base without the table: as before
        return None
    return Terms(conn, login, day, rows, pricer) if rows else None


# ---- the tables of the office and the cabinet --------------------------------------------------------------------------------------

def progress_table(conn, today: str) -> List[dict]:
    """«Прогресс клиентов (текущий период)»: every program acting now (by the version of its period's first day) × its clients."""
    people = clients(conn)
    out = []
    for p in programs(conn, today):
        period = period_of(p["data"]["period"], today)
        got = results(conn, p["id"], period, people)
        if got["version"] is None or not got["version"]["data"]["on"]:
            continue
        for row in got["rows"]:
            out.append(dict(row, program=p, period=period, data=got["version"]["data"]))
    return out


def to_give(conn, today: str) -> List[dict]:
    """«К начислению»: per program, its last finished period — who met the conditions and has no decision yet (plus the decisions).
    A client deleted from the list: only its decisions made (an award given stays in the period), never «ждёт начисления»."""
    people = clients(conn, with_deleted=True)
    from .users_admin import deleted_logins
    gone = deleted_logins(conn)
    out = []
    for p in programs(conn, today):
        period = prev_period(period_of(p["data"]["period"], today))
        got = results(conn, p["id"], period, people)
        if got["version"] is None or not got["version"]["data"]["on"]:
            continue
        rows = [r for r in got["rows"] if (r["met"] and r["login"] not in gone) or r["award"] is not None]
        out.append({"program": p, "period": period, "data": got["version"]["data"], "rows": rows,
                    "waiting": [r for r in rows if r["award"] is None and not r["reward"]["skip"]]})
    return out


def check(conn, program_id: int, today: str) -> dict:
    """«Проверить на прошлом месяце»: the program as it is now (its version of today) run on the last finished period — who would meet
    the conditions and what it would get. Nothing written."""
    found = program(conn, program_id, today)
    if found is None:
        raise KpiError("Такой программы нет: обновите страницу.")
    data = found["data"]
    period = prev_period(period_of(data["period"], today))
    start, end = bounds(period)
    rows = []
    for c in eligible(conn, data, period):
        got = facts(conn, c["login"], start, end, data["brands"], data["season"])
        ok = met(data, got)
        rows.append(dict(c, facts=got, met=ok, reward=reward_of(conn, data, got, c["login"], period) if ok else None))
    rows.sort(key=lambda r: (not r["met"], r["name"].casefold()))
    total = round(sum(r["reward"]["amount"] for r in rows if r["met"] and not r["reward"]["skip"]), 2)
    return {"period": period, "rows": rows, "met": sum(1 for r in rows if r["met"]), "bonus_total": total}


def cabinet(conn, login: str, today: str) -> Optional[dict]:
    """The client's cabinet: its programs acting now (the conditions, the progress, the reward), the bonus balance, the discounts it has
    now and its last awards. None — no program acts and nothing of its own (no bonus, no discount): the block is not shown."""
    login = users.normalize(login)
    me = [c for c in clients(conn) if c["login"] == login]
    mine = []
    for p in programs(conn, today):
        period = period_of(p["data"]["period"], today)
        start, end = bounds(period)
        version = version_at(conn, p["id"], start)
        if version is None or not version["data"]["on"] or not eligible(conn, version["data"], period, me):
            continue
        data = version["data"]
        got = facts(conn, login, start, today[:10] if today[:10] < end else end, data["brands"], data["season"])
        mine.append({"name": data["name"], "period": period, "period_words": period_words(period), "end": end, "data": data, "facts": got,
                     "bars": bars(data, got), "met": met(data, got), "reward": _reward_words(conn, data)})
    terms = active_terms(conn, login, today)
    balance = bonus_balance(conn, login)
    if not mine and not terms and abs(balance) <= CENT:
        return None
    discounts = [{"pct": pct, "brands": sorted(b.upper() for b in brands)} for pct, brands in terms]
    given = [a for a in awards(conn, login, limit=12) if a["status"] == "accrued" and not a["undone_at"]]
    return {"programs": mine, "balance": balance, "discounts": discounts, "awards": given}


def _reward_words(conn, data: dict) -> str:
    """The reward of a program as the client reads it (no figures of ours: only what it gets)."""
    r = data["reward"]
    if r["method"] == "bonus":
        return ("бонус %s ₽" % _rub(r["bonus"])) if r["bonus_kind"] == "fix" else "бонус %s %% от суммы заказов периода" % _pct(r["bonus"])
    if r["method"] == "terms":
        return "доп. скидка %s %% на следующий период%s" % (_pct(r["pct"]), (" (бренды: %s)" % ", ".join(b.upper() for b in r["pct_brands"]))
                                                           if r["pct_brands"] else "")
    return "уровень выше на %d %s в следующем месяце" % (r["steps"], "ступень" if r["steps"] == 1 else "ступени")


def summary_words(conn, data: dict) -> dict:
    """The lines of a program for the office's list: «Кому», the conditions, the reward."""
    from . import b2b_clients
    tiers = {t["code"]: t["name"] for t in _tiers(conn)}
    who = data["who"]
    if who["mode"] == "tiers":
        whom = "уровни: " + ", ".join(tiers.get(c, c) for c in who["tiers"])
    elif who["mode"] == "kinds":
        whom = "тип: " + ", ".join(b2b_clients.KINDS.get(k, k) for k in who["kinds"])
    elif who["mode"] == "clients":
        whom = "клиенты: %d" % len(who["clients"])
    else:
        whom = WHO["all"]
    parts = []
    for key, _label, unit in CONDS:
        v = data["conds"].get(key)
        if v is not None:
            parts.append("%s ≥ %s %s" % ({"tyres": "шин", "sum": "сумма", "orders": "заказов"}[key], _rub(v), unit))
    cond = (" и " if data["mode"] == "all" else " или ").join(parts)
    if data["brands"] or data["season"]:
        cond += " (только шины%s%s)" % ((" брендов " + ", ".join(b.upper() for b in data["brands"])) if data["brands"] else "",
                                        (", сезон «%s»" % SEASONS[data["season"]]) if data["season"] else "")
    return {"who": whom, "conds": cond, "reward": _reward_words(conn, data), "period": PERIODS[data["period"]], "accrue": ACCRUE[data["accrue"]]}
