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
CODES = ("start", "partner", "key", "flagman")    # the codes of the first levels (DEFAULTS); the levels are a list of the settings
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
# 2026-12-25 (the owner: «админ-панель — всему голова»): the levels are a list edited in «B2B → Программы» — add, change, remove a level,
# its thresholds and its discount; the levels, «первый месяц» and the guard are versions with «Действует с», an author, a history and
# «Отменить» (as «ЕЖ для всех товаров», calc_terms). The switch «on» is not versioned (as before). The value saved before under
# SETTINGS_KEY is the first version «действует всегда» (from ""): the prices and the levels after the change are those of before.
# The client's price takes the version in force today; the recount of a month — the version in force on its 1st.

VERSIONS_KEY = "b2b_program.versions"
VERSIONED = ("tiers", "first", "guard_pct")
TIERS_MAX = 10
SEED_BY = "начальные настройки"


def _today() -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) + timedelta(hours=3)).date().isoformat()     # Moscow, as the panel's local_iso


def _raw(conn) -> dict:
    raw = store.get_state(conn, SETTINGS_KEY)
    try:
        saved = json.loads(raw) if raw else {}
    except ValueError:
        saved = {}
    return saved if isinstance(saved, dict) else {}


def _legacy(saved: dict) -> dict:
    """The settings as they were read before the versions (DEFAULTS where nothing is saved; an old level keeps its figures by its code)."""
    out = json.loads(json.dumps(DEFAULTS))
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


def versions(conn) -> List[dict]:
    """Every version of the levels (the undone ones too), by id. None saved: the one version «действует всегда» of the old value."""
    raw = store.get_state(conn, VERSIONS_KEY)
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        got = None
    if isinstance(got, dict) and isinstance(got.get("versions"), list):
        out = [v for v in got["versions"] if isinstance(v, dict) and isinstance(v.get("tiers"), list) and v["tiers"]]
        if out:
            return sorted(out, key=lambda v: int(v.get("id") or 0))
    old = _legacy(_raw(conn))
    return [dict({k: old[k] for k in VERSIONED}, id=1, **{"from": ""}, at="", by=SEED_BY, undone="")]


def _live(vs: List[dict]) -> List[dict]:
    return sorted((v for v in vs if not v.get("undone")), key=lambda v: (str(v.get("from") or ""), int(v.get("id") or 0)))


def version_on(conn, day: str, vs: Optional[List[dict]] = None) -> dict:
    """The version in force on `day` (the latest «Действует с» not after it; the same day — the one saved later)."""
    live = _live(vs if vs is not None else versions(conn))
    found = [v for v in live if str(v.get("from") or "") <= day]
    return found[-1] if found else live[0]


def latest(conn, vs: Optional[List[dict]] = None) -> dict:
    """The version that acts last (the planned one, if any): the form of «B2B → Программы» edits it."""
    return _live(vs if vs is not None else versions(conn))[-1]


def settings(conn, day: Optional[str] = None) -> dict:
    """The settings as they act on `day` (today by default): the switch and «hand_bonus» as saved, the levels, «первый месяц» and the guard
    of the version in force that day."""
    saved = _raw(conn)
    out = _legacy(saved)
    v = version_on(conn, str(day or _today())[:10])
    for key in VERSIONED:
        out[key] = json.loads(json.dumps(v[key]))
    return out


def enabled(conn) -> bool:
    return bool(_raw(conn).get("on", DEFAULTS["on"]))


def tier_info(s: dict, code: str) -> dict:
    for t in s["tiers"]:
        if t["code"] == code:
            return t
    return s["tiers"][0]


def codes(s: dict) -> List[str]:
    """The codes of the levels of the settings, from the lowest."""
    return [t["code"] for t in s["tiers"]]


def tier_name(conn, code: str, s: Optional[dict] = None) -> str:
    """The name of a level: of the settings `s`, else of any version (the newest first; a level removed since), else the code itself."""
    if s is not None:
        for t in s["tiers"]:
            if t["code"] == code:
                return t["name"]
    for v in reversed(versions(conn)):
        for t in v["tiers"]:
            if isinstance(t, dict) and t.get("code") == code:
                return str(t.get("name") or code)
    return str(code or "")


def all_tiers(conn, today: Optional[str] = None) -> List[dict]:
    """The levels of today's version, then the levels of the planned versions that are not in it yet (the limit of debt shows them all)."""
    today = str(today or _today())[:10]
    vs = versions(conn)
    out = [dict(t) for t in version_on(conn, today, vs)["tiers"]]
    seen = {t["code"] for t in out}
    for v in _live(vs):
        if str(v.get("from") or "") > today:
            for t in v["tiers"]:
                if t["code"] not in seen:
                    seen.add(t["code"])
                    out.append(dict(t))
    return out[:1] + sorted(out[1:], key=lambda t: (int(t["from"]), int(t["orders"])))     # by the thresholds: «the level below» is real


def _removed(conn, code: str) -> Optional[dict]:
    """The figures of a level as the last version that had it (a level removed since), or None."""
    for v in reversed(versions(conn)):
        for t in v["tiers"]:
            if isinstance(t, dict) and t.get("code") == code:
                return t
    return None


def resolve(conn, s: dict, code: str) -> str:
    """The level of the settings `s` a code acts as: itself; a level removed (a version with a date, even in the middle of a month) — the
    nearest level of `s` below it by its thresholds (the last version that had it) — for the price, the step, the name and the limit."""
    if code in codes(s):
        return code
    old = _removed(conn, code)
    if old is None:
        return s["tiers"][0]["code"]
    found = s["tiers"][0]["code"]
    for t in s["tiers"]:
        if int(t["from"]) <= int(old.get("from") or 0) and int(t.get("orders") or 0) <= int(old.get("orders") or 0):
            found = t["code"]
    return found


def _number(value, field: str, low: float, high: float, text: str) -> float:
    raw = str(value or "").strip().replace(" ", "")
    if not _NUMBER.match(raw):
        raise ProgramError(text, field)
    number = float(raw.replace(",", "."))
    if not low <= number <= high:
        raise ProgramError(text, field)
    return number


def _new_code(vs: List[dict]) -> str:
    """A code never used by any version (a removed level's code is never given again: the history keeps its name)."""
    used = {t.get("code") for v in vs for t in v["tiers"] if isinstance(t, dict)}
    n = 4
    for code in used:
        m = re.match(r"^t(\d+)$", str(code or ""))
        if m:
            n = max(n, int(m.group(1)))
    n += 1
    while "t%d" % n in used:
        n += 1
    return "t%d" % n


def _tier_row(form, key: str, name: str, bottom: bool) -> dict:
    pct = _number(form.get("pct_" + key), "pct_" + key, 0, PCT_MAX, "Скидка уровня: число от 0 до %g %%." % PCT_MAX)
    low = 0 if bottom else int(_number(form.get("from_" + key), "from_" + key, 1, FROM_MAX, "Порог уровня: целое число шин от 1 до %d." % FROM_MAX))
    few = 0 if bottom else int(_number(form.get("orders_" + key), "orders_" + key, 1, ORDERS_MAX,
                                       "Порог уровня: целое число заказов от 1 до %d." % ORDERS_MAX))
    return {"name": name, "from": low, "orders": few, "pct": pct}


def clean_settings(form, current: dict, vs: Optional[List[dict]] = None) -> dict:
    """The levels, «первый месяц» and the guard typed in «B2B → Программы» over the version `current` (the form's fields: name_/from_/
    orders_/pct_ of each level by its code, drop_<code> = 1 removes it, the fields «_new» add one), checked; raises ProgramError.
    The levels go by their thresholds (they must grow); the lowest (from 0) stays and is never removed."""
    vs = vs if vs is not None else [current]
    tiers = []
    for i, t in enumerate(current["tiers"]):
        code = t["code"]
        if form.get("drop_" + code) == "1":
            if i == 0:
                raise ProgramError("Нижний уровень (с первого заказа) удалить нельзя: его можно переименовать и сменить скидку.", "drop_" + code)
            continue
        name = " ".join(str(form.get("name_" + code) or "").split())[:NAME_MAX] or t["name"]
        tiers.append(dict(_tier_row(form, code, name, i == 0), code=code))
    name = " ".join(str(form.get("name_new") or "").split())[:NAME_MAX]
    if name:
        if len(tiers) >= TIERS_MAX:
            raise ProgramError("Уровней не больше %d." % TIERS_MAX, "name_new")
        if name.lower() in {t["name"].lower() for t in tiers}:
            raise ProgramError("Уровень «%s» уже есть: дайте новому другое название." % name, "name_new")
        tiers.append(dict(_tier_row(form, "new", name, False), code=_new_code(vs)))
    elif any(str(form.get(k + "_new") or "").strip() for k in ("from", "orders", "pct")):
        raise ProgramError("Новый уровень: напишите название.", "name_new")
    bottom, rest = tiers[0], sorted(tiers[1:], key=lambda t: (t["from"], t["orders"]))
    tiers = [bottom] + rest
    for i in range(1, len(tiers)):
        for key, field in (("from", "from_"), ("orders", "orders_")):
            if not tiers[i - 1][key] < tiers[i][key]:
                code = tiers[i]["code"]
                raise ProgramError("Пороги уровней должны расти: «%s» больше «%s» и по шинам, и по заказам." % (tiers[i]["name"], tiers[i - 1]["name"]),
                                   field + (code if any(c["code"] == code for c in current["tiers"]) else "new"))
    out = {"tiers": [{"code": t["code"], "name": t["name"], "from": t["from"], "orders": t["orders"], "pct": t["pct"]} for t in tiers]}
    first = str(form.get("first") or "")
    if first and first not in codes(out):
        raise ProgramError("Уровень первого месяца: выберите из оставшихся уровней.", "first")
    out["first"] = first or (current["first"] if current["first"] in codes(out) else out["tiers"][0]["code"])
    out["guard_pct"] = _number(form.get("guard_pct"), "guard_pct", 0, GUARD_MAX, "Предохранитель: число от 0 до %g %%." % GUARD_MAX)
    return out


def _from_day(value, today: str) -> str:
    """«Действует с» of the form: a date not before today. The field absent — «действует всегда» (from "": the switch of «Модули»)."""
    if value is None:
        return ""
    text = str(value).strip()
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError
        date.fromisoformat(text)
    except ValueError:
        raise ProgramError("«Действует с»: укажите дату.", "valid_from")
    if text < today:
        raise ProgramError("«Действует с»: не раньше сегодняшнего дня. Прошлые месяцы и цены оформленных заказов не меняются.", "valid_from")
    return text


def _ru_day(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(str(day or "")) == 10 else "всегда"


def in_use(conn, today: str, day: str = "") -> Dict[str, List[str]]:
    """{level's code: [the clients]} of the levels a client has now: this month's level and the month of the version's day `day` (the
    stored one or the rule's), a level set for a later month, a pinned level. Such a level is never removed."""
    month = month_of(today)
    out: Dict[str, List[str]] = {}
    from .users_admin import deleted_logins
    gone = deleted_logins(conn)                        # a client deleted from the list holds no level

    def add(code, login):
        if code and login not in gone and login not in out.setdefault(code, []):
            out[code].append(login)
    months = sorted({month, month_of(day)} if day and month_of(day) > month else {month})
    for login in sellers(conn):
        for m in months:
            add(tier_of(conn, login, m, raw=True)["code"], login)
    for login, code in conn.execute("SELECT login, tier FROM b2b_program_month WHERE kind = 'bought' AND month >= ?", (month,)):
        add(code, login)
    for login, code in conn.execute("SELECT login, pin_tier FROM b2b_program_client WHERE pin_tier != ''"):
        add(code, login)
    return out


def _check_used(conn, kept: List[str], today: str, vs: List[dict], day: str = "") -> None:
    used = in_use(conn, today, day)
    gone = [code for code in used if code not in kept]
    if gone:
        names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
        parts = ["«%s» — %s" % (tier_name(conn, code), ", ".join(names.get(x, x) for x in used[code])) for code in gone]
        raise ProgramError("Уровень стоит у клиентов: сначала смените уровень у клиентов (карточка клиента → «Программа»): %s." % "; ".join(parts),
                           "drop_" + gone[0])


def save_settings(conn, form, now: str, author: str, today: Optional[str] = None) -> bool:
    """Saves the switch (not versioned) and, when the levels, «первый месяц» or the guard differ from the latest version, a new version
    «Действует с» (form «valid_from»). The journal gets «было → стало». False: nothing changed."""
    today = str(today or now)[:10]
    saved = _raw(conn)
    was_on = bool(saved.get("on", DEFAULTS["on"]))
    vs = versions(conn)
    base = latest(conn, vs)
    new = clean_settings(form, base, vs)
    day = _from_day(form.get("valid_from"), today) if "valid_from" in form else ""
    on = form.get("on") == "1"
    changed_levels = any(new[k] != base[k] for k in VERSIONED)
    if not changed_levels and on == was_on:
        return False
    if changed_levels:
        if str(base.get("from") or "") > day:
            raise ProgramError("Уже запланирована версия с %s: новая — не раньше этой даты (или сначала отмените запланированную)."
                               % _ru_day(base["from"]), "valid_from")
        _check_used(conn, codes(new), today, vs, day)
        version = dict(new, id=max(int(v.get("id") or 0) for v in vs) + 1, at=now, by=author, undone="", **{"from": day})
        store.set_state(conn, VERSIONS_KEY, json.dumps({"versions": vs + [version]}, ensure_ascii=False))   # the old value: the first version
    if on != was_on:
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (SETTINGS_KEY, json.dumps(dict(saved, on=on), ensure_ascii=False)))
    s = settings(conn, now[:10])
    if on and not was_on:                                    # the program starts acting now for every client with «Продаёт»
        for login in sellers(conn):
            _start(conn, login, s, now, author)
    was = dict({k: base[k] for k in VERSIONED}, on=was_on, hand_bonus=saved.get("hand_bonus", DEFAULTS["hand_bonus"]))
    store.write_audit(conn, now, author, "b2b_program_settings",
                      {"was": was, "now": dict(new if changed_levels else {k: base[k] for k in VERSIONED}, on=on, hand_bonus=was["hand_bonus"]),
                       "from": day if changed_levels else None})       # commits
    return True


def set_on(conn, on: bool, now: str, author: str) -> bool:
    """The switch of the section alone («Модули»): the levels are not touched."""
    return save_settings(conn, dict(_form_of(latest(conn)), on="1" if on else ""), now, author)


def _form_of(v: dict) -> dict:
    form = {"first": v["first"], "guard_pct": "%g" % float(v["guard_pct"])}
    for t in v["tiers"]:
        form.update({"name_" + t["code"]: t["name"], "pct_" + t["code"]: "%g" % float(t["pct"]), "from_" + t["code"]: str(int(t["from"])),
                     "orders_" + t["code"]: str(int(t["orders"]))})
    return form


def undoable(conn, today: str, vs: Optional[List[dict]] = None) -> Optional[dict]:
    """The version «Отменить» acts on: the last saved one (live) that is not in force yet or came in force today; never the only one."""
    vs = vs if vs is not None else versions(conn)
    live = [v for v in vs if not v.get("undone")]
    if len(live) < 2:
        return None
    last = max(live, key=lambda v: int(v.get("id") or 0))
    return last if str(last.get("from") or "") >= today else None


def undo_version(conn, version_id, now: str, author: str, today: Optional[str] = None) -> dict:
    """«Отменить» the last version (undoable): marked undone, kept in the history; the version before it acts again. A level a client
    has now must stay; the journal keeps «было → станет»."""
    today = str(today or now)[:10]
    vs = versions(conn)
    found = undoable(conn, today, vs)
    if found is None or str(found["id"]) != str(version_id):
        raise ProgramError("Отменить можно только последнюю версию, которая ещё не вступила в силу или вступила сегодня. "
                           "Чтобы изменить уровни, сохраните новую версию.", "undo")
    rest = [v for v in vs if v is not found]
    after = version_on(conn, today, rest)
    kept = set(codes(after))
    for v in _live(rest):
        if str(v.get("from") or "") > today:
            kept |= set(codes(v))
    _check_used(conn, list(kept), today, rest, str(found.get("from") or ""))
    found["undone"], found["undone_by"] = now, author
    store.set_state(conn, VERSIONS_KEY, json.dumps({"versions": vs}, ensure_ascii=False))
    store.write_audit(conn, now, author, "b2b_program_settings_undo",
                      {"id": found["id"], "from": found.get("from") or "", "was": {k: found[k] for k in VERSIONED},
                       "now": {k: after[k] for k in VERSIONED}})
    return found


def _tier_text(t: dict, bottom: bool) -> str:
    return "%s%s, скидка %s %%" % (t["name"], "" if bottom else " (от %d зак. или %d шин)" % (int(t["orders"]), int(t["from"])), "%g" % float(t["pct"]))


def diff(was: Optional[dict], now: dict) -> List[str]:
    """«было → стало» of two versions in words."""
    if was is None:
        return ["начальные настройки: " + "; ".join(_tier_text(t, i == 0) for i, t in enumerate(now["tiers"]))]
    out = []
    old = {t["code"]: t for t in was["tiers"]}
    new = {t["code"]: t for t in now["tiers"]}
    for i, t in enumerate(now["tiers"]):
        o = old.get(t["code"])
        if o is None:
            out.append("добавлен уровень " + _tier_text(t, i == 0))
            continue
        parts = []
        if o["name"] != t["name"]:
            parts.append("название «%s» → «%s»" % (o["name"], t["name"]))
        if int(o["orders"]) != int(t["orders"]):
            parts.append("заказов от %d → %d" % (int(o["orders"]), int(t["orders"])))
        if int(o["from"]) != int(t["from"]):
            parts.append("шин от %d → %d" % (int(o["from"]), int(t["from"])))
        if float(o["pct"]) != float(t["pct"]):
            parts.append("скидка %g → %g %%" % (float(o["pct"]), float(t["pct"])))
        if parts:
            out.append("«%s»: %s" % (t["name"], ", ".join(parts)))
    for t in was["tiers"]:
        if t["code"] not in new:
            out.append("удалён уровень «%s»" % t["name"])
    if was["first"] != now["first"]:
        name = lambda v, c: next((t["name"] for t in v["tiers"] if t["code"] == c), c)     # noqa: E731
        out.append("первый месяц «%s» → «%s»" % (name(was, was["first"]), name(now, now["first"])))
    if float(was["guard_pct"]) != float(now["guard_pct"]):
        out.append("предохранитель %g → %g %%" % (float(was["guard_pct"]), float(now["guard_pct"])))
    return out or ["без изменений"]


def history_view(conn, today: Optional[str] = None) -> dict:
    """«История изменений уровней»: the versions, the newest first, each with its state (current / future / old / undone), «было → стало»
    against the version that acted before it, and whether «Отменить» acts on it."""
    today = str(today or _today())[:10]
    vs = versions(conn)
    current = version_on(conn, today, vs)
    undo = undoable(conn, today, vs)
    rows = []
    for v in sorted(vs, key=lambda v: int(v.get("id") or 0), reverse=True):
        before = [x for x in _live([x for x in vs if int(x.get("id") or 0) < int(v.get("id") or 0)])
                  if str(x.get("from") or "") <= str(v.get("from") or "")]
        prev = before[-1] if before else None
        state = ("undone" if v.get("undone") else "future" if str(v.get("from") or "") > today else "current" if v is current else "old")
        rows.append(dict(v, state=state, changes=diff(prev, v), can_undo=undo is v,
                         back=diff(v, prev) if prev is not None else []))
    return {"rows": rows, "current": current, "latest": latest(conn, vs), "planned": latest(conn, vs) is not current}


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
    s = settings(conn, now[:10])
    if new["sells"] and s["on"]:
        _start(conn, login, s, now, author)
    store.write_audit(conn, now, author, "b2b_program_models", {"login": login, "was": {k: was[k] for k in new}, "now": new})
    return True


def sells(conn, login: str) -> bool:
    """The program prices this client now: the section's switch AND the client's «Продаёт»."""
    return enabled(conn) and models(conn, login)["sells"]


def sellers(conn) -> List[str]:
    """The clients with «Продаёт»; a client deleted from the list («Пользователи → Удалить») is out: no level of a new month, no
    «Уровень стоит у клиентов» (its months written stay)."""
    from .users_admin import deleted_logins
    gone = deleted_logins(conn)
    return [r[0] for r in conn.execute("SELECT login FROM b2b_program_client WHERE sells = 1 ORDER BY login") if r[0] not in gone]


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
    code = s["tiers"][0]["code"]
    for t in s["tiers"]:
        need_orders = int(t.get("orders") or 0)
        if count >= int(t["from"]) or (need_orders and orders_n >= need_orders):
            code = t["code"]
    return code


def step(s: dict, was: str, count: int, orders_n: int = 0) -> str:
    """The level of the next month: by the tyres or the orders bought; up any number of steps, down one step at most."""
    order = codes(s)
    got = order.index(tier_by_count(s, count, orders_n))
    before = order.index(was) if was in order else 0          # a level removed since: as the lowest (it never drops below what it got)
    return order[got] if got >= before else order[max(got, before - 1)]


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
    """The level of the month by the rule (its own stored row not looked at): the first month or the step from the month before — by the
    version of the levels in force on the month's 1st (`s` is not used for the rule since the versions, 2026-12-25)."""
    s = settings(conn, month + "-01")
    first = _first_month(conn, login)
    if first is None and not models(conn, login)["sells"]:     # a client without «Продаёт»: its level by the month before, no history
        orders_n, count = counts(conn, login, prev_month(month))
        return {"month": month, "code": tier_by_count(s, count, orders_n), "count": count, "orders": orders_n, "source": "recount",
                "reason": "", "stored": False}
    if first is None or month <= first:
        return {"month": month, "code": s["first"], "count": 0, "orders": 0, "source": "first", "reason": "", "stored": False}
    was = tier_of(conn, login, prev_month(month), s, raw=True)
    orders_n, count = counts(conn, login, prev_month(month))
    return {"month": month, "code": step(s, resolve(conn, s, was["code"]), count, orders_n), "count": count, "orders": orders_n, "source": "recount",
            "reason": "", "stored": False, "was": was["code"]}


def pin_of(conn, login: str) -> Optional[dict]:
    """The level the administrator pinned to the client («закрепить», a priority over the recount) or None."""
    row = conn.execute("SELECT pin_tier, pin_since, pin_reason FROM b2b_program_client WHERE login = ?", (users.normalize(login),)).fetchone()
    if not row or not row[0]:
        return None
    return {"code": row[0], "since": row[1], "reason": row[2]}


def _pinned(conn, login: str, month: str) -> Optional[dict]:
    pin = pin_of(conn, login)
    if pin is None or month < (pin["since"] or ""):
        return None
    stored = _stored(conn, login, month) or {}
    return {"month": month, "code": pin["code"], "count": stored.get("count", 0), "orders": stored.get("orders", 0), "source": "pinned",
            "reason": pin["reason"], "stored": True, "pinned": True}


def tier_of(conn, login: str, month: str, s: Optional[dict] = None, raw: bool = False) -> dict:
    """The client's level of a month: the stored one (the recount of the 1st, the first month, a hand change), else as the rule gives it
    (the recount has not run yet: the same figures it will write). A level removed from `s` acts as the nearest level below it (resolve:
    the code, the name, the discount); `raw` — the code as written, with its own name (the history of the client)."""
    s = s or settings(conn)
    login = users.normalize(login)
    found = _pinned(conn, login, month) or _stored(conn, login, month) or _computed(conn, login, month, s)
    if raw:
        return dict(found, name=tier_name(conn, found["code"], s), pct=float(tier_info(s, resolve(conn, s, found["code"]))["pct"]))
    code = resolve(conn, s, found["code"])
    return dict(found, code=code, written=found["code"], name=tier_name(conn, code, s), pct=float(tier_info(s, code)["pct"]))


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
    if code not in codes(settings(conn, now[:10])):
        raise ProgramError("Выберите уровень.", "tier")
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise ProgramError("Напишите причину: она попадёт в журнал.", "reason")
    if pin_of(conn, login) is not None:
        raise ProgramError("Уровень закреплён: сначала снимите закрепление.", "tier")
    s = settings(conn)
    was = tier_of(conn, login, month, s, raw=True)                 # the journal's «было»: the level as written (a removed one too)
    conn.execute("INSERT OR REPLACE INTO b2b_program_month (login, month, kind, tier, count, orders, source, reason, at, author) "
                 "VALUES (?, ?, 'bought', ?, ?, ?, ?, ?, ?, ?)",
                 (login, month, code, was.get("count", 0), was.get("orders", 0), source if source in SOURCES else "manual", reason, now, author))
    store.write_audit(conn, now, author, "b2b_program_tier", {"login": login, "month": month, "was": was["code"], "now": code, "reason": reason,
                                                              "was_name": tier_name(conn, was["code"], s), "now_name": tier_name(conn, code, s)})


def set_pin(conn, login: str, code: str, reason, month: str, now: str, author: str) -> bool:
    """«Закрепить уровень» (the owner 2026-12-08: the administrator sets the level and its priority): from `month` on the client has the
    level `code` whatever it bought, the recount of the 1st does not change it; a reason is needed. `code` '' — «Снять закрепление»: the
    month stays at the pinned level (written), the recount goes on from it next month. The journal: b2b_program_pin. False: nothing changed."""
    login = users.normalize(login)
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    was = pin_of(conn, login)
    if code:
        if code not in codes(settings(conn, now[:10])):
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
                                                             "now": code, "reason": reason, "was_name": tier_name(conn, was["code"]) if was else "",
                                                             "now_name": tier_name(conn, code) if code else ""})
    return True


START_REASON = "задан при создании клиента"


def clean_start(form, conn=None) -> Tuple[str, bool]:
    """«Уровень B2B» of «Новый клиент»: ('' — авто по объёму, or a level's code; pinned). Raises ProgramError."""
    code = str(form.get("tier") or "")
    if code and code not in (codes(settings(conn)) if conn is not None else CODES):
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
    return [tier_of(conn, login, r[0], s, raw=True) for r in rows]


def progress(conn, login: str, today: str, s: Optional[dict] = None) -> dict:
    """«Ваш уровень»: the level of this month, the tyres bought in it so far, the level they give next month and how many tyres are left
    to the next one (bought only; the issued ones come with «Выдаёт»)."""
    s = s or settings(conn, today)
    month = month_of(today)
    now = tier_of(conn, login, month, s)
    orders_n, count = counts(conn, login, month)
    s = settings(conn, next_month(month) + "-01")            # the next month's level and its goals: by the version of its 1st
    nxt = resolve(conn, s, now["code"]) if now.get("pinned") else step(s, resolve(conn, s, now["code"]), count, orders_n)
    goals = [{"name": t["name"], "code": t["code"], "left": int(t["from"]) - count,
              "left_orders": max(0, int(t.get("orders") or 0) - orders_n)} for t in s["tiers"][(codes(s).index(nxt) if nxt in codes(s) else -1) + 1:]
             if not now.get("pinned")]                                  # a pinned level: the recount does not change it, no goals
    upper = goals[0] if goals else None
    top = int(tier_info(s, upper["code"])["from"]) if upper else 0
    top_orders = int(tier_info(s, upper["code"]).get("orders") or 0) if upper else 0
    bar = max(round(100 * count / top) if top else 0, round(100 * orders_n / top_orders) if top_orders else 0) if upper else 100
    nxt_info = tier_info(s, nxt) if nxt in codes(s) else {"code": nxt, "name": tier_name(conn, nxt), "from": 0, "orders": 0, "pct": now["pct"]}
    return {"month": month, "tier": now, "bought": count, "orders": orders_n, "next": nxt_info, "next_month": next_month(month),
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
    s = settings(conn, today[:10])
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
    s = settings(conn, today[:10])                           # the client's price: the version in force today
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
    s = settings(conn, today[:10])
    month = month_of(today)
    names = {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
    from .users_admin import deleted_logins
    gone = deleted_logins(conn)
    out = []
    for login, sells_, issues, hands in conn.execute("SELECT login, sells, issues, hands FROM b2b_program_client "
                                                    "WHERE sells = 1 OR issues = 1 OR hands = 1 ORDER BY login").fetchall():
        if login in gone:                                   # deleted from the list («Пользователи → Удалить»): not a client of now
            continue
        row = {"login": login, "name": names.get(login, login), "sells": bool(sells_), "issues": bool(issues), "hands": bool(hands)}
        row["formats"] = ", ".join(name for key, name, _h in MODELS if row[key])
        if sells_:
            row["progress"] = progress(conn, login, today, s)
            row["month"] = month_orders(conn, login, month)
            if check:
                row["check"] = dict(_computed(conn, login, month, s))
                row["check"]["name"] = tier_name(conn, row["check"]["code"], s)
                row["check"]["was_name"] = tier_name(conn, row["check"].get("was") or s["first"], s)
        out.append(row)
    return out


def month_valid(value: str) -> bool:
    return bool(_MONTH.match(str(value or "")))


def today_month() -> str:
    return date.today().isoformat()[:7]
