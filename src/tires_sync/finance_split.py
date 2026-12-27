"""«Финансы → Раздел прибыли» (the owner 2026-11-30, ТЗ «Финансы» §2, §4 п.3, §7): who of the participants gets or gives back how much
for a period. The owner and the partner only (panel/routes_finance_split).

The settings (typed by the owner; never in the code; the tables split_member / split_channel / split_share since 2026-12-03, the rules
of the articles in app_state SETTINGS_KEY): the participants (any number; a name, «держатель активов» or «партнёр», the logins of the panel
whose «Получено на карту» is money on their hands; «выключен» instead of removed once named), the channels of sales — the accounts of Avito
by their label in the table «Заказы» («Аккаунт», order_sheet.account_label), «Сайт» and own ones by «Откуда» of the order — each with the
versions of its shares by «Действует с» (100 % a version; a day takes the version in force on it) and the articles of a channel.

The count of a period (`compute`):
- per account: the tyres sold, the tyres the points are paid for (with the refused ones), the gross profit (наценка) — from the rows of a
  period the owner checked and imported (finance_verified_row) for its days, from the panel (the sales, order_report) for the other days;
- the expenses of «Расходы» of the period, all of them before the split: an account's own (its Avito, a partner's subscription: «Чей
  расход» of the row, else the article's rule), the payments to the points (article «Выплата точкам» or «Чей расход» = точки) shared by
  the tyres the points are paid for, the other common ones shared by the tyres sold; the days of an imported period take the expenses of
  the import only (the file is the truth there; the others are listed, never deleted);
- the net profit of an account, plus the corrections written into the period, shared by the shares in force on the day of each sum (a
  shared expense lies on its day in each channel by the channel's part); one version in the period: the whole net profit, as always;
- «Вернуть расходы»: what a participant paid from his own money (the expenses with «Кто платил»); the money given for the expenses
  («Выдано на расходы») and not spent by its giver stays with the holder: it goes back to the giver and off the holder's;
- «На руках»: the money of the clients on the participant's card («Получено на карту» of his logins; an imported period: the file's);
- the result = the share + the expenses to pay back − on hands: plus — gets it from the turnover, minus — gives it to the turnover.

«Закрыть период» keeps the count as it was (finance_period) and gives the act (.xlsx); the rows of a closed period are never changed
(finance.check_open), a correction goes into a later period with its reason in the journal."""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import finance, users
from .finance import FinanceError, _event, _money, _ru_day, check_amount, check_comment, check_day

SETTINGS_KEY = "finance_split_settings"
MOVED_KEY = "finance_split_tables"          # app_state: when the settings moved to the tables (move_settings)
ROLES = {"holder": "держатель активов", "partner": "партнёр"}
KINDS = {"avito": "Авито", "site": "Сайт", "own": "Свой"}
SITE_LABEL, SITE_POSITION = "Сайт", 1000
# The channels of the orders without an Avito chat (the owner 2026-12-08): by «Откуда» — the clients' catalog «B2B», a hand-over of a point
# «Точки», an order the office typed itself «Офис», the bot «Бот» (2026-12-22; «Сайт»: the channel «Сайт»). Made once (ensure_auto_channels), the shares as those of
# account 1 at that moment; app_state AUTO_KEY {role: channel id}: renamed or hidden by the owner — never made again.
AUTO_KEY = "split_auto_channels"
AUTO_CHANNELS = (("b2b", "B2B"), ("office", "Офис"), ("points", "Точки"), ("bot", "Бот"))     # «Бот»: the owner 2026-12-22
AUTO_POSITION = 1001
MADE_KEY = "made"                                    # in AUTO_KEY: the ids of the channels made (not the owner's taken as they are)
SOURCE_ROLE = {"shop": "b2b", "pvz": "points", "bot": "bot"}   # any other «Откуда» (avito, repeat, none) of an order without a chat: «Офис»
# «Откуда» whose channel wins over the signature of the responsible and over a chat (the owner 2026-12-22, was 2026-12-09 «подпись
# главнее»): the clients' catalog «B2B», the site «Сайт», the bot «Бот». A channel chosen by hand and a channel of the settings with that
# «Откуда» still win; no such channel — as before (the signature)
SOURCE_FIRST = ("shop", "site", "bot")
MAX_NAME, MAX_MEMBERS, MAX_ACCOUNTS, MAX_RULES, MAX_ALIASES = 40, 50, 40, 50, 10
POINTS_ARTICLE = "Выплата точкам"          # finance.DEFAULT_ARTICLES, finance_file.PAYOUT_ARTICLE
SPLIT_COMMON, SPLIT_POINTS, SPLIT_ACCOUNT = "common", "points", "acc:"
RULE_COMMON, RULE_POINTS = "@common", "@points"      # a rule of an article (save_rules) that is not an account: shared as the common / the points'
RULE_NAMES = {RULE_COMMON: "общий — по проданным шинам", RULE_POINTS: "как выплаты точкам — по шинам к оплате точкам"}
CENT = 0.005


class SplitError(FinanceError):
    """The split cannot be counted, closed or imported; the text says why."""


def _norm(text) -> str:
    return " ".join(str(text or "").replace("ё", "е").replace("Ё", "Е").lower().split())


def _name(value, what: str) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise SplitError("%s: впишите название." % what)
    if len(text) > MAX_NAME:
        raise SplitError("%s: не длиннее %d знаков." % (what, MAX_NAME))
    return text


# ---- the settings -----------------------------------------------------------------------------------------------------------------------
# The participants, the channels and the versions of the shares live in tables (split_member, split_channel, split_share; the owner
# 2026-12-03); app_state SETTINGS_KEY keeps the rules of the articles and next_id, and — untouched since move_settings — the members and the
# accounts of before (the way back to the code of before).

def _raw(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _shares_of(text) -> Dict[int, float]:
    try:
        raw = json.loads(text or "{}")
    except ValueError:
        raw = {}
    return {int(k): float(v) for k, v in (raw if isinstance(raw, dict) else {}).items() if str(k).isdigit() and float(v)}


def _list_of(text) -> List[str]:
    try:
        raw = json.loads(text or "[]")
    except ValueError:
        raw = []
    return [str(x) for x in raw] if isinstance(raw, list) else []


def move_settings(conn, now: str) -> None:
    """Once (store._migrate): the settings of app_state → the tables, 1:1 — the participants with their ids (the rows of «Расходы»,
    «Выдано на расходы», the wallets and the imports name them by id), the accounts as channels «Авито» with their other labels, the
    shares of each as its one version since always (valid_from ''); and the channel «Сайт» (no shares, no rule: nothing goes to it until
    the owner sets them). app_state keeps the old value as it was."""
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (MOVED_KEY,)).fetchone():
        return
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not conn.execute("SELECT 1 FROM app_state WHERE key = ?", (MOVED_KEY,)).fetchone():        # another process was first
            raw = _raw(conn)
            members = [m for m in raw.get("members") or [] if isinstance(m, dict) and isinstance(m.get("id"), int)]
            for i, m in enumerate(members):
                conn.execute("INSERT OR IGNORE INTO split_member (id, name, role, logins, active, position) VALUES (?,?,?,?,1,?)",
                             (m["id"], str(m.get("name") or ""), m.get("role") if m.get("role") in ROLES else "partner",
                              json.dumps(sorted(str(x) for x in m.get("logins") or []), ensure_ascii=False), i))
            accounts = [a for a in raw.get("accounts") or [] if isinstance(a, dict) and a.get("label")]
            for i, a in enumerate(accounts):
                cur = conn.execute("INSERT INTO split_channel (label, kind, aliases, position) VALUES (?, 'avito', ?, ?)",
                                   (str(a["label"]), json.dumps([str(x) for x in a.get("aliases") or []], ensure_ascii=False), i))
                shares = {str(k): float(v) for k, v in (a.get("shares") or {}).items() if str(k).isdigit() and float(v)}
                if shares:
                    conn.execute("INSERT INTO split_share (channel_id, valid_from, shares, author, created_at) VALUES (?, '', ?, 'server', ?)",
                                 (cur.lastrowid, json.dumps(shares), now))
            if not any(_norm(a["label"]) == _norm(SITE_LABEL) or _norm(SITE_LABEL) in {_norm(x) for x in a.get("aliases") or []} for a in accounts):
                conn.execute("INSERT INTO split_channel (label, kind, position) VALUES (?, 'site', ?)", (SITE_LABEL, SITE_POSITION))
            conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (MOVED_KEY, now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _channels(conn) -> List[dict]:
    versions: Dict[int, List[dict]] = {}
    for r in conn.execute("SELECT id, channel_id, valid_from, shares, author, created_at FROM split_share WHERE deleted_at = '' "
                          "ORDER BY valid_from, id"):
        versions.setdefault(r[1], []).append({"id": r[0], "from": r[2], "shares": _shares_of(r[3]), "author": r[4], "created_at": r[5]})
    out = []
    for r in conn.execute("SELECT id, label, kind, aliases, source, hidden, position FROM split_channel ORDER BY position, id"):
        own = versions.get(r[0], [])
        out.append({"id": r[0], "label": r[1], "kind": r[2] if r[2] in KINDS else "own", "aliases": _list_of(r[3]), "source": r[4],
                    "hidden": bool(r[5]), "position": r[6], "versions": own, "shares": dict(own[-1]["shares"]) if own else {}})
    return out


def settings(conn) -> dict:
    """{"members": every participant (also «выключен»: active False), "channels": every channel, "accounts": the channels with shares
    (those the split counts), "rules", "next_id"}. «shares» of a channel: its latest version; «versions»: all, by «Действует с»."""
    raw = _raw(conn)
    members = [{"id": r[0], "name": r[1], "role": r[2] if r[2] in ROLES else "partner", "logins": _list_of(r[3]), "active": bool(r[4])}
               for r in conn.execute("SELECT id, name, role, logins, active FROM split_member ORDER BY position, id")]
    channels = _channels(conn)
    rules = {str(k): str(v) for k, v in (raw.get("rules") or {}).items()}
    next_id = raw.get("next_id") if isinstance(raw.get("next_id"), int) else 0
    return {"members": members, "channels": channels, "accounts": [c for c in channels if c["versions"]], "rules": rules,
            "next_id": max([next_id] + [m["id"] + 1 for m in members] + [1]), "auto_made": sorted(made_channels(conn))}


def auto_channels(conn) -> Dict[str, int]:
    """{role: channel id} of the channels of ensure_auto_channels (a role whose channel is not there any more: left out)."""
    there = {r[0] for r in conn.execute("SELECT id FROM split_channel")}
    return {str(k): int(v) for k, v in _auto_raw(conn).items() if k != MADE_KEY and isinstance(v, int) and v in there}


def _auto_raw(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (AUTO_KEY,)).fetchone()
    try:
        raw = json.loads(row[0]) if row else {}
    except ValueError:
        raw = {}
    return raw if isinstance(raw, dict) else {}


def made_channels(conn) -> set:
    """The channels ensure_auto_channels made itself (not those of the owner it took): shown only when a period has something of them."""
    return {int(x) for x in _auto_raw(conn).get(MADE_KEY) or [] if isinstance(x, int)}


def ensure_auto_channels(conn, now: str) -> Dict[str, int]:
    """The channels «B2B», «Офис», «Точки» (the owner 2026-12-08) and «Бот» (2026-12-22), each once: a channel the owner already has by that name (or another
    label) is taken as it is; else a new one («Свой»), its shares — the versions of account 1 (the first channel «Авито» with shares) as
    they are now; the owner changes them with «Действует с». Nothing while no account has shares yet (a new base: the next start).
    The money of before is untouched: a closed period keeps its count; only the orders no channel took before go to them. One process at
    a time (BEGIN IMMEDIATE, read again inside: the panel and a timer starting at once make them once)."""
    if all(role in _auto_raw(conn) for role, _ in AUTO_CHANNELS):
        return auto_channels(conn)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        made = _auto_raw(conn)
        channels = _channels(conn)
        first = next((c for c in channels if c["kind"] == "avito" and c["versions"]), None)
        if first is not None and not all(role in made for role, _ in AUTO_CHANNELS):
            new_ids = [int(x) for x in made.get(MADE_KEY) or [] if isinstance(x, int)]
            position = max([AUTO_POSITION - 1] + [c["position"] for c in channels]) + 1
            for role, label in AUTO_CHANNELS:
                if role in made:
                    continue
                have = next((c for c in channels if _norm(label) == _norm(c["label"]) or _norm(label) in {_norm(x) for x in c["aliases"]}), None)
                if have is not None:
                    made[role] = have["id"]
                    continue
                cid = conn.execute("INSERT INTO split_channel (label, kind, position) VALUES (?, 'own', ?)", (label, position)).lastrowid
                position += 1
                for v in first["versions"]:
                    conn.execute("INSERT INTO split_share (channel_id, valid_from, shares, author, created_at) VALUES (?,?,?,?,?)",
                                 (cid, v["from"], json.dumps({str(k): x for k, x in v["shares"].items()}), "server", now))
                made[role] = cid
                new_ids.append(cid)
                _event(conn, now, "server", "split", cid, "settings", "Раздел прибыли, новый канал: %s (заказы без чата Авито; доли — как у «%s»)"
                       % (label, first["label"]))
            made[MADE_KEY] = new_ids
            conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (AUTO_KEY, json.dumps(made)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return auto_channels(conn)


def plain(data: dict) -> dict:
    """The settings as JSON keeps them (a closed period's snapshot): the ids of the shares as texts."""
    def chan(c):
        return dict(c, shares={str(k): v for k, v in c["shares"].items()},
                    versions=[dict(v, shares={str(k): x for k, x in v["shares"].items()}) for v in c["versions"]])
    return dict(data, channels=[chan(c) for c in data["channels"]], accounts=[chan(c) for c in data["accounts"]])


def _save_raw(conn, **values) -> None:
    raw = _raw(conn)
    raw.update(values)
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (SETTINGS_KEY, json.dumps(raw, ensure_ascii=False)))


def member_names(conn, data: Optional[dict] = None) -> Dict[int, str]:
    data = data or settings(conn)
    return {m["id"]: m["name"] for m in data["members"]}


def _member_label(names: Dict[int, str], member_id) -> str:
    return names.get(member_id, "участник №%s (удалён из настроек)" % member_id) if member_id else ""


def used_members(conn) -> set:
    found = {r[0] for r in conn.execute("SELECT payer FROM finance_expense WHERE payer IS NOT NULL AND deleted_at = ''")}
    for giver, holder in conn.execute("SELECT giver, holder FROM finance_advance WHERE deleted_at = ''"):
        found |= {giver, holder}
    for (hand,) in conn.execute("SELECT hand_json FROM finance_import WHERE deleted_at = ''"):
        found |= {int(k) for k in json.loads(hand or "{}") if str(k).isdigit()}
    for (shares,) in conn.execute("SELECT shares FROM split_share WHERE deleted_at = ''"):
        found |= set(_shares_of(shares))
    from . import finance_ledger
    return found | finance_ledger.used_members(conn)


def _member_text(m: dict) -> str:
    return "%s (%s%s)" % (m["name"], ROLES[m["role"]], ", выключен" if not m.get("active", True) else "")


def save_members(conn, rows: List[dict], now: str, author: str) -> None:
    """rows: [{"id" (int or None for a new one), "name", "role", "logins": [...], "active" (default on)}] — the whole list, in its order;
    an empty name on a new row is skipped. A participant left out (or his name erased) is removed — not when he is named in «Расходы»,
    «Выдано на расходы», an import or the shares: «выключить» him then."""
    data = settings(conn)
    old = {m["id"]: m for m in data["members"]}
    out, seen = [], set()
    used = used_members(conn)
    next_id = max([data["next_id"]] + [i + 1 for i in old] + [u + 1 for u in used])
    for r in rows:
        if not str(r.get("name") or "").strip():
            continue                                                     # a new row left empty, or a participant whose name was erased
        name = _name(r.get("name"), "Участник")
        if _norm(name) in seen:
            raise SplitError("Участник «%s» записан дважды." % name)
        seen.add(_norm(name))
        role = r.get("role") if r.get("role") in ROLES else None
        if role is None:
            raise SplitError("Участник «%s»: выберите роль." % name)
        member_id = r.get("id") if r.get("id") in old else None
        if member_id is None:
            member_id, next_id = next_id, next_id + 1
        out.append({"id": member_id, "name": name, "role": role, "active": bool(r.get("active", True)),
                    "logins": sorted({users.normalize(x) for x in r.get("logins") or [] if str(x).strip()})})
    taken = {}
    for m in out:
        for login in m["logins"]:
            if login in taken:
                raise SplitError("Пользователь %s указан у двух участников (%s и %s): «на руках» должны быть у одного." % (login, taken[login], m["name"]))
            taken[login] = m["name"]
    if len(out) > MAX_MEMBERS:
        raise SplitError("Участников не больше %d." % MAX_MEMBERS)
    gone = set(old) - {m["id"] for m in out}
    busy = gone & used
    if busy:
        raise SplitError("Нельзя убрать: %s — указан в расходах, «Выдано на расходы», импорте или долях; его можно выключить."
                         % ", ".join(old[i]["name"] for i in sorted(busy)))
    for member_id in gone:
        conn.execute("DELETE FROM split_member WHERE id = ?", (member_id,))
    for i, m in enumerate(out):
        conn.execute("INSERT INTO split_member (id, name, role, logins, active, position) VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                     "name = excluded.name, role = excluded.role, logins = excluded.logins, active = excluded.active, position = excluded.position",
                     (m["id"], m["name"], m["role"], json.dumps(m["logins"], ensure_ascii=False), int(m["active"]), i))
    _save_raw(conn, next_id=next_id)
    _event(conn, now, author, "split", 0, "settings", "Раздел прибыли, участники: " + ("; ".join(_member_text(m) for m in out) or "нет"))


def add_member(conn, name, role, now: str, author: str) -> int:
    """«+ Добавить участника»: one more at the end of the list."""
    data = settings(conn)
    rows = [dict(m) for m in data["members"]] + [{"id": None, "name": name, "role": role, "logins": []}]
    if not str(name or "").strip():
        raise SplitError("Участник: впишите имя.")
    save_members(conn, rows, now, author)
    return max(m["id"] for m in settings(conn)["members"])


def names_login(conn, login: str) -> bool:
    """A login a participant's «на руках» is counted by (users.login_taken: never handed to another person by a rename)."""
    return any(login in m["logins"] for m in settings(conn)["members"])


def rename_login(conn, old: str, new: str) -> None:
    """users.rename_login, inside its transaction: the participant keeps the money got on the card under the new login."""
    for member_id, logins in [(r[0], _list_of(r[1])) for r in conn.execute("SELECT id, logins FROM split_member")]:
        if old in logins:
            conn.execute("UPDATE split_member SET logins = ? WHERE id = ?",
                         (json.dumps(sorted({new if x == old else x for x in logins}), ensure_ascii=False), member_id))


def check_share(value) -> float:
    text = str(value if value is not None else "").replace(",", ".").replace("%", "").strip()
    if not text:
        return 0.0
    try:
        share = float(text)
    except ValueError:
        raise SplitError("Доля: число от 0 до 100.")
    if share != share or not 0 <= share <= 100:
        raise SplitError("Доля: число от 0 до 100.")
    return round(share, 4)


def _pct_text(value: float) -> str:
    return ("%.4f" % value).rstrip("0").rstrip(".")


def _shares_text(names: Dict[int, str], shares: Dict[int, float]) -> str:
    return ", ".join("%s %s%%" % (_member_label(names, k), _pct_text(v)) for k, v in shares.items()) or "нет"


# ---- the channels -----------------------------------------------------------------------------------------------------------------------

def _aliases(text) -> List[str]:
    items = text if isinstance(text, list) else str(text or "").split(",")
    return [a for a in (" ".join(str(x).split()) for x in items) if a][:MAX_ALIASES]


def _check_unique(channels: List[dict]) -> None:
    seen, sources = {}, {}
    for c in channels:
        for key in [c["label"]] + c["aliases"]:
            if _norm(key) in seen and seen[_norm(key)] != c["label"]:
                raise SplitError("Подпись «%s» записана у двух каналов." % key)
            seen[_norm(key)] = c["label"]
        if c.get("source"):
            if c["source"] in sources:
                raise SplitError("«Откуда» «%s» выбрано у двух каналов (%s и %s)." % (source_name(c["source"]), sources[c["source"]], c["label"]))
            sources[c["source"]] = c["label"]


def source_name(code: str) -> str:
    from . import orders
    return orders.SOURCES.get(code, code)


def check_source(value, kind: str) -> str:
    from . import orders
    text = str(value or "").strip()
    if not text:
        return ""
    if kind == "avito":
        raise SplitError("Канал Авито определяется по аккаунту заказа: «Откуда» выбирается только у сайта и своих каналов.")
    if text not in orders.SOURCES:
        raise SplitError("«Откуда»: выберите из списка.")
    return text


def add_channel(conn, label, kind, now: str, author: str) -> int:
    """«+ Добавить канал»: a new channel (no shares yet: the split counts it once it has them)."""
    label = _name(label, "Канал")
    if kind not in KINDS:
        raise SplitError("Канал: выберите вид.")
    channels = _channels(conn)
    if len(channels) >= MAX_ACCOUNTS:
        raise SplitError("Каналов не больше %d." % MAX_ACCOUNTS)
    _check_unique(channels + [{"label": label, "aliases": [], "source": ""}])
    position = max([c["position"] for c in channels if c["position"] < SITE_POSITION] + [-1]) + 1
    cur = conn.execute("INSERT INTO split_channel (label, kind, position) VALUES (?,?,?)", (label, kind, position))
    _event(conn, now, author, "split", cur.lastrowid, "settings", "Раздел прибыли, новый канал: %s (%s)" % (label, KINDS[kind]))
    return int(cur.lastrowid)


def save_channels(conn, rows: List[dict], now: str, author: str) -> None:
    """rows: [{"id", "label", "aliases" (text, comma-separated), "source", "hidden"}] of the channels there are (a channel is never deleted:
    «скрыть»). A renamed channel keeps its old label among its other labels: the rows of before (the table's «Аккаунт», «Чей расход»,
    the corrections) still find it; the rules of the articles follow it."""
    channels = {c["id"]: c for c in _channels(conn)}
    new = {}
    renamed = {}
    for r in rows:
        try:
            cid = int(r.get("id"))
        except (TypeError, ValueError):
            continue
        old = channels.get(cid)
        if old is None:
            continue
        label = _name(r.get("label"), "Канал")
        aliases = _aliases(r.get("aliases"))
        if label != old["label"]:
            renamed[old["label"]] = label
            if _norm(old["label"]) not in {_norm(a) for a in aliases + [label]}:
                aliases = (aliases + [old["label"]])[-MAX_ALIASES:]
        aliases = [a for a in dict.fromkeys(aliases) if _norm(a) != _norm(label)]
        new[cid] = dict(old, label=label, aliases=aliases, source=check_source(r.get("source"), old["kind"]), hidden=bool(r.get("hidden")))
    full = [new.get(c["id"], c) for c in channels.values()]
    _check_unique(full)
    changes = []
    for cid, c in new.items():
        old = channels[cid]
        if (c["label"], c["aliases"], c["source"], c["hidden"]) == (old["label"], old["aliases"], old["source"], old["hidden"]):
            continue
        conn.execute("UPDATE split_channel SET label = ?, aliases = ?, source = ?, hidden = ? WHERE id = ?",
                     (c["label"], json.dumps(c["aliases"], ensure_ascii=False), c["source"], int(c["hidden"]), cid))
        changes.append("%s%s%s%s%s" % (("%s → %s" % (old["label"], c["label"])) if c["label"] != old["label"] else c["label"],
                                       (" · другие подписи: " + (", ".join(c["aliases"]) or "нет")) if c["aliases"] != old["aliases"] else "",
                                       (" · «Откуда»: " + (source_name(c["source"]) if c["source"] else "нет")) if c["source"] != old["source"] else "",
                                       " · скрыт" if c["hidden"] and not old["hidden"] else "",
                                       " · показан" if old["hidden"] and not c["hidden"] else ""))
    if renamed:
        raw = _raw(conn)
        rules = {k: renamed.get(v, v) for k, v in (raw.get("rules") or {}).items()}
        _save_raw(conn, rules=rules)
    if changes:
        _event(conn, now, author, "split", 0, "settings", "Раздел прибыли, каналы: " + "; ".join(changes))


def _last_closed_end(conn) -> str:
    row = conn.execute("SELECT MAX(end_day) FROM finance_period").fetchone()
    return row[0] or "" if row else ""


def _check_version_day(conn, valid_from: str) -> None:
    """A version of the shares never reaches into a closed period (its count is kept as it was closed, never counted again)."""
    last = _last_closed_end(conn)
    if last and (not valid_from or valid_from <= last):
        raise SplitError("Доли: дата «Действует с» — после последнего закрытого периода (по %s включительно): закрытые периоды "
                         "не пересчитываются." % _ru_day(last))


def save_share_version(conn, channel_id, valid_from, shares: dict, now: str, author: str) -> int:
    """A version of the shares of a channel from «Действует с» (a version of that very day is replaced: the old one is kept deleted).
    The shares add up to 100 %; a participant «выключен» gets none."""
    data = settings(conn)
    channel = next((c for c in data["channels"] if str(c["id"]) == str(channel_id)), None)
    if channel is None:
        raise SplitError("Доли: такого канала нет.")
    valid_from = check_day(valid_from) if str(valid_from or "").strip() else ""
    if not valid_from and channel["versions"]:
        raise SplitError("Доли канала «%s»: укажите дату «Действует с»." % channel["label"])
    _check_version_day(conn, valid_from)
    members = {m["id"]: m for m in data["members"]}
    clean = {}
    for k, v in (shares or {}).items():
        if not str(k).isdigit() or int(k) not in members:
            continue
        share = check_share(v)
        if share:
            if not members[int(k)]["active"]:
                raise SplitError("Доли: участник «%s» выключен — ему доля не ставится." % members[int(k)]["name"])
            clean[int(k)] = share
    total = sum(clean.values())
    if abs(total - 100) > 0.01:
        raise SplitError("Канал «%s»: сумма долей %s %% — нужно 100 %%." % (channel["label"], _pct_text(total)))
    same = [v for v in channel["versions"] if v["from"] == valid_from]
    for v in same:
        conn.execute("UPDATE split_share SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, v["id"]))
    cur = conn.execute("INSERT INTO split_share (channel_id, valid_from, shares, author, created_at) VALUES (?,?,?,?,?)",
                       (channel["id"], valid_from, json.dumps({str(k): v for k, v in clean.items()}), author, now))
    names = member_names(conn, data)
    _event(conn, now, author, "split", cur.lastrowid, "settings", "Раздел прибыли, доли канала %s %s: %s%s" % (
        channel["label"], ("с " + _ru_day(valid_from)) if valid_from else "с начала", _shares_text(names, clean),
        (" (было: %s)" % _shares_text(names, same[-1]["shares"])) if same else ""))
    return int(cur.lastrowid)


def delete_share_version(conn, version_id, now: str, author: str) -> None:
    row = conn.execute("SELECT id, channel_id, valid_from, shares FROM split_share WHERE id = ? AND deleted_at = ''", (version_id,)).fetchone()
    if row is None:
        raise SplitError("Такой версии долей нет (или она удалена).")
    _check_version_day(conn, row[2])
    left = conn.execute("SELECT COUNT(*) FROM split_share WHERE channel_id = ? AND deleted_at = ''", (row[1],)).fetchone()[0]
    if left <= 1:
        raise SplitError("Это единственная версия долей канала: поставьте новую, а не удаляйте.")
    conn.execute("UPDATE split_share SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row[0]))
    label = (conn.execute("SELECT label FROM split_channel WHERE id = ?", (row[1],)).fetchone() or [""])[0]
    _event(conn, now, author, "split", row[0], "settings", "Раздел прибыли, удалена версия долей канала %s %s: %s" % (
        label, ("с " + _ru_day(row[2])) if row[2] else "с начала", _shares_text(member_names(conn), _shares_of(row[3]))))


def save_accounts(conn, rows: List[dict], now: str, author: str) -> None:
    """The first way of the settings (kept for its callers): rows [{"label", "aliases" (text, comma-separated), "shares": {member id: %}}]
    — each a channel «Авито» (found by its label or another label, else added) with its shares since always (its versions replaced by
    one: only while no period is closed). An empty row is skipped; the shares of an account add up to 100 %."""
    data = settings(conn)
    names = member_names(conn, data)
    out = []
    for r in rows:
        if not str(r.get("label") or "").strip():
            if any(str(v).strip() for v in (r.get("shares") or {}).values()):
                raise SplitError("Доли без аккаунта: впишите подпись аккаунта.")
            continue
        label = _name(r.get("label"), "Аккаунт")
        shares = {int(k): check_share(v) for k, v in (r.get("shares") or {}).items() if int(k) in names}
        shares = {k: v for k, v in shares.items() if v}
        total = sum(shares.values())
        if abs(total - 100) > 0.01:
            raise SplitError("Аккаунт «%s»: сумма долей %s %% — нужно 100 %%." % (label, _pct_text(total)))
        out.append({"label": label, "aliases": _aliases(r.get("aliases")), "shares": shares, "source": ""})
    keep = [c for c in data["channels"] if _norm(c["label"]) not in {_norm(o["label"]) for o in out}]
    _check_unique([dict(c, source="") for c in keep if not c["versions"]] + out)
    if len(out) > MAX_ACCOUNTS:
        raise SplitError("Аккаунтов не больше %d." % MAX_ACCOUNTS)
    if out:
        _check_version_day(conn, "")
    for i, a in enumerate(out):
        found = next((c for c in data["channels"] if _norm(c["label"]) == _norm(a["label"])), None)
        if found:
            conn.execute("UPDATE split_channel SET aliases = ?, position = ? WHERE id = ?", (json.dumps(a["aliases"], ensure_ascii=False), i, found["id"]))
            cid = found["id"]
        else:
            cid = conn.execute("INSERT INTO split_channel (label, kind, aliases, position) VALUES (?, 'avito', ?, ?)",
                               (a["label"], json.dumps(a["aliases"], ensure_ascii=False), i)).lastrowid
        conn.execute("UPDATE split_share SET deleted_at = ?, deleted_by = ? WHERE channel_id = ? AND deleted_at = ''", (now, author, cid))
        conn.execute("INSERT INTO split_share (channel_id, valid_from, shares, author, created_at) VALUES (?, '', ?, ?, ?)",
                     (cid, json.dumps({str(k): v for k, v in a["shares"].items()}), author, now))
    for c in keep:                                                  # an account left out: no shares any more (the channel stays)
        if c["versions"]:
            conn.execute("UPDATE split_share SET deleted_at = ?, deleted_by = ? WHERE channel_id = ? AND deleted_at = ''", (now, author, c["id"]))
    _event(conn, now, author, "split", 0, "settings", "Раздел прибыли, доли: " + ("; ".join(
        "%s — %s" % (a["label"], ", ".join("%s %s%%" % (names[k], _pct_text(v)) for k, v in a["shares"].items())) for a in out) or "нет"))


def save_rules(conn, rows: List[Tuple[str, str]], now: str, author: str) -> None:
    """[(article, channel label or RULE_COMMON / RULE_POINTS)]: an expense of the article without its own «Чей расход» is the channel's,
    a common one (shared by the tyres sold) or shared as the payments to the points (by the tyres the points are paid for)."""
    data = settings(conn)
    labels = {a["label"] for a in data["channels"]} | set(RULE_NAMES)
    rules = {}
    for article, label in rows:
        if not str(article or "").strip() and not str(label or "").strip():
            continue
        article = finance.check_article(article)
        if label not in labels:
            raise SplitError("Статья «%s»: выберите канал из настроек или правило." % article)
        rules[article] = label
    if len(rules) > MAX_RULES:
        raise SplitError("Правил статей не больше %d." % MAX_RULES)
    _save_raw(conn, rules=rules)
    _event(conn, now, author, "split", 0, "settings", "Раздел прибыли, статьи каналов: " + ("; ".join(
        "%s → %s" % (k, RULE_NAMES.get(v, v)) for k, v in rules.items()) or "нет"))


def check_split_to(conn, value) -> str:
    """«Чей расход» of a row: '' (by the article), «common», «points» or «acc:<label>» of an account of the settings."""
    text = str(value or "").strip()
    if text in ("", SPLIT_COMMON, SPLIT_POINTS):
        return text
    if text.startswith(SPLIT_ACCOUNT) and text[len(SPLIT_ACCOUNT):] in {a["label"] for a in settings(conn)["channels"]}:
        return text
    raise FinanceError("Чей расход: выберите из списка.")


def check_member(conn, value) -> Optional[int]:
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    if not text.isdigit() or int(text) not in member_names(conn):
        raise FinanceError("Кто платил: выберите участника из настроек раздела прибыли.")
    return int(text)


def split_label(value: str) -> str:
    if value == SPLIT_COMMON:
        return "общий"
    if value == SPLIT_POINTS:
        return "точки"
    if value.startswith(SPLIT_ACCOUNT):
        return "аккаунт " + value[len(SPLIT_ACCOUNT):]
    return "по статье"


def expense_note(conn, e: dict) -> str:
    out = ""
    if e.get("split_to"):
        out += " · чей: " + split_label(e["split_to"])
    if e.get("wallet"):
        from . import finance_ledger
        out += " · откуда: " + finance_ledger.wallet_label(conn, e["wallet"])
    elif e.get("payer"):
        out += " · платил: " + _member_label(member_names(conn), e["payer"])
    return out


def target(e: dict, data: dict) -> Tuple[str, str]:
    """Where an expense goes: ("points", ""), ("account", label) or ("common", "")."""
    split_to = e.get("split_to") or ""
    if split_to == SPLIT_POINTS:
        return SPLIT_POINTS, ""
    if split_to == SPLIT_COMMON:
        return SPLIT_COMMON, ""
    if split_to.startswith(SPLIT_ACCOUNT):
        return "account", split_to[len(SPLIT_ACCOUNT):]
    if e["article"] == POINTS_ARTICLE:
        return SPLIT_POINTS, ""
    rule = data["rules"].get(e["article"])
    if rule == RULE_POINTS:
        return SPLIT_POINTS, ""
    if rule == RULE_COMMON:
        return SPLIT_COMMON, ""
    if rule:
        return "account", rule
    return SPLIT_COMMON, ""


def account_of(data: dict, label: str) -> str:
    """The channel of the settings a label of the table (or of a file) names — by its label or an alias; else the label itself."""
    key = _norm(label)
    for a in data.get("channels", data["accounts"]):
        if key == _norm(a["label"]) or key in {_norm(x) for x in a["aliases"]}:
            return a["label"]
    return " ".join(str(label or "").split()) or "без аккаунта"


# ---- «Выдано на расходы» ----------------------------------------------------------------------------------------------------------------

ADVANCE_FIELDS = ("id", "day", "giver", "holder", "amount", "comment", "batch_id", "author", "created_at")


def _advance(conn, row_id) -> dict:
    row = conn.execute("SELECT %s FROM finance_advance WHERE id = ? AND deleted_at = ''" % ", ".join(ADVANCE_FIELDS), (row_id,)).fetchone()
    if row is None:
        raise FinanceError("Такой записи нет (или она удалена).")
    return dict(zip(ADVANCE_FIELDS, row))


def _advance_text(conn, r: dict) -> str:
    names = member_names(conn)
    return "%s · %s → %s · %s%s" % (r["day"], _member_label(names, r["giver"]), _member_label(names, r["holder"]), _money(r["amount"]),
                                    (" · " + r["comment"]) if r["comment"] else "")


def add_advance(conn, day, giver, holder, amount, comment, now: str, author: str, batch_id=None) -> int:
    row = {"day": check_day(day), "giver": check_member(conn, giver), "holder": check_member(conn, holder), "amount": check_amount(amount),
           "comment": check_comment(comment)}
    if not row["giver"] or not row["holder"]:
        raise FinanceError("Выдано на расходы: выберите, кто дал и у кого деньги.")
    if row["giver"] == row["holder"]:
        raise FinanceError("Выдано на расходы: кто дал и у кого деньги — разные участники.")
    finance.check_open(conn, row["day"])
    cur = conn.execute("INSERT INTO finance_advance (day, giver, holder, amount, comment, batch_id, author, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", (row["day"], row["giver"], row["holder"], row["amount"], row["comment"], batch_id,
                                                      author, now, now))
    _event(conn, now, author, "advance", cur.lastrowid, "add", "Выдано на расходы: " + _advance_text(conn, row))
    return cur.lastrowid


def delete_advance(conn, row_id, now: str, author: str) -> None:
    old = _advance(conn, row_id)
    finance.check_open(conn, old["day"])
    conn.execute("UPDATE finance_advance SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row_id))
    finance.check_open(conn, old["day"])                    # again, the write lock is ours now: closed while this write waited — refused
    _event(conn, now, author, "advance", row_id, "delete", "Выдано на расходы — удалено: " + _advance_text(conn, old))


def list_advances(conn, start: str, end: str) -> List[dict]:
    return [dict(zip(ADVANCE_FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM finance_advance WHERE deleted_at = '' AND day BETWEEN ? AND ? ORDER BY day DESC, id DESC" % ", ".join(ADVANCE_FIELDS),
        (start, end))]


# ---- corrections of a closed period -----------------------------------------------------------------------------------------------------

ADJUST_FIELDS = ("id", "day", "account", "amount", "reason", "period_id", "author", "created_at")


def check_signed(value) -> float:
    text = str(value or "").replace(" ", "").replace(" ", "").replace(",", ".").replace("−", "-").strip()
    try:
        amount = float(text)
    except ValueError:
        raise SplitError("Сумма корректировки: число, со знаком «−», если уменьшает прибыль.")
    if amount != amount or not 0 < abs(amount) <= finance.MAX_AMOUNT:
        raise SplitError("Сумма корректировки: не 0 и не больше 10 000 000 ₽.")
    return round(amount, 2)


@finance.locked
def add_adjust(conn, day, account, amount, reason, period_id, now: str, author: str) -> int:
    day = check_day(day)
    labels = {a["label"] for a in settings(conn)["channels"]}
    if account not in labels:
        raise SplitError("Корректировка: выберите аккаунт.")
    reason = " ".join(str(reason or "").split())
    if not reason:
        raise SplitError("Корректировка: напишите причину.")
    reason = check_comment(reason)
    amount = check_signed(amount)
    period = None
    if str(period_id or "").strip():
        period = get_period(conn, int(period_id)) if str(period_id).isdigit() else None
        if period is None:
            raise SplitError("Корректировка: такого закрытого периода нет.")
        if day <= period["end"]:
            raise SplitError("Корректировка закрытого периода ставится датой после его конца (%s)." % _ru_day(period["end"]))
    finance.check_open(conn, day)
    cur = conn.execute("INSERT INTO finance_split_adjust (day, account, amount, reason, period_id, author, created_at) VALUES (?,?,?,?,?,?,?)",
                       (day, account, amount, reason, period["id"] if period else None, author, now))
    _event(conn, now, author, "split", cur.lastrowid, "adjust", "Корректировка %s · аккаунт %s · %s%s · %s" % (
        day, account, "+" if amount > 0 else "−", _money(abs(amount)),
        (" · исправляет период %s–%s" % (_ru_day(period["start"]), _ru_day(period["end"]))) if period else "") + " · " + reason)
    return cur.lastrowid


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    """The journal inside the write transaction (store.write_audit commits: the row and its record would part)."""
    from . import store
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?, ?, ?, ?)",
                 (now, store.actor(author), action, json.dumps(detail, ensure_ascii=False)))


@finance.locked
def delete_adjust(conn, row_id, now: str, author: str) -> None:
    row = conn.execute("SELECT %s FROM finance_split_adjust WHERE id = ? AND deleted_at = ''" % ", ".join(ADJUST_FIELDS), (row_id,)).fetchone()
    if row is None:
        raise SplitError("Такой корректировки нет (или она удалена).")
    old = dict(zip(ADJUST_FIELDS, row))
    finance.check_open(conn, old["day"])
    conn.execute("UPDATE finance_split_adjust SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row_id))
    late = old["account"] == POINTS_LATE
    if late:
        _audit(conn, now, author, "points_late_undone", {"amount": round(-old["amount"], 2), "day": old["day"], "period_id": old["period_id"],
                                                         "reason": old["reason"]})
    _event(conn, now, author, "split", row_id, "adjust_delete", "Корректировка удалена: %s · %s · %s · %s" % (
        old["day"], "точкам" if late else old["account"], _money(old["amount"]) if old["amount"] > 0 else "−" + _money(-old["amount"]), old["reason"]))


def list_adjusts(conn, start: str, end: str) -> List[dict]:
    """The corrections of a channel; those of the points' accrual are expenses (list_points_late)."""
    return [dict(zip(ADJUST_FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM finance_split_adjust WHERE deleted_at = '' AND account != ? AND day BETWEEN ? AND ? ORDER BY day, id"
        % ", ".join(ADJUST_FIELDS), (POINTS_LATE, start, end))]


# ---- what the points were accrued for a closed period after its closing (the owner 2026-12-26) -------------------------------------------
# The ledger of the points («Выплаты точкам») may still change on the days of a closed period (a bonus given later, an order issued with an
# earlier date); the closed count never does, so that money lay in no period. It is shown (points_late) and only by a press of the owner
# written as ONE correction of today (count_points_late): a row of finance_split_adjust with the account POINTS_LATE and the closed
# period's id. It is an expense «Точкам» of its day, shared as the points' accrual (period_expenses); its amount is ± to the profit, as any
# correction: −300 = 300 ₽ more for the points.

POINTS_LATE = "@points"


def list_points_late(conn, start: str = "", end: str = "", period_id: Optional[int] = None) -> List[dict]:
    """The corrections «Доначислено точкам за закрытый период» dated start..end, or of one closed period."""
    where, args = ("period_id = ?", (period_id,)) if period_id is not None else ("day BETWEEN ? AND ?", (start, end))
    return [dict(zip(ADJUST_FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM finance_split_adjust WHERE deleted_at = '' AND account = ? AND %s ORDER BY day, id"
        % (", ".join(ADJUST_FIELDS), where), (POINTS_LATE,) + args)]


def _imports_of(conn, start: str, end: str) -> List[dict]:
    """The imports that touch the days, a part of one too («Дашборд» takes any days; _batches_in refuses a part)."""
    return [b for b in imports(conn) if b["start"] <= end and b["end"] >= start]


def _late_day(day: str, batches: List[dict]) -> bool:
    """The points' accrual of the day is the panel's: in the ledger and not in an import (the rule of period_expenses)."""
    from . import point_payouts
    return day >= point_payouts.LEDGER_FROM and not any(b["start"] <= day <= b["end"] for b in batches)


def points_late(conn, period_id: Optional[int] = None) -> List[dict]:
    """The closed periods (one by `period_id`) whose points' accrual differs now from the saved one: {"id", "start", "end", "amount" (now by
    the ledger − saved at the closing − the corrections written for it; below 0: an accrual was taken off), "manual": the corrections of
    the channels typed by hand for that period}. No difference, or a period closed before the accrual was counted — not listed. Reading
    only."""
    from . import point_payouts
    found = []
    for p in periods(conn):
        saved = closed_points(conn, p["id"]) if period_id is None or p["id"] == int(period_id) else None
        if saved is not None:
            found.append((p, saved))
    if not found:
        return []
    first, last = min(p["start"] for p, _ in found), max(p["end"] for p, _ in found)
    ledger = points_accrued(point_payouts.ledger_report(conn, first, last, "9999-12-31"))       # the very count of period_expenses
    out = []
    for p, saved in found:
        batches = _imports_of(conn, p["start"], p["end"])
        live = sum(v for day, v in ledger.items() if p["start"] <= day <= p["end"] and _late_day(day, batches))
        counted = -sum(a["amount"] for a in list_points_late(conn, period_id=p["id"]))
        amount = round(live - sum(saved.values()) - counted, 2)
        if abs(amount) >= CENT:
            manual = [dict(zip(ADJUST_FIELDS, r)) for r in conn.execute(
                "SELECT %s FROM finance_split_adjust WHERE deleted_at = '' AND account != ? AND period_id = ? ORDER BY day, id"
                % ", ".join(ADJUST_FIELDS), (POINTS_LATE, p["id"]))]
            out.append({"id": p["id"], "start": p["start"], "end": p["end"], "amount": amount, "manual": manual})
    return out


def count_points_late(conn, period_id: int, expect, now: str, author: str) -> dict:
    """«Учесть в следующем периоде»: the difference of points_late as one correction dated today. Counted anew under the write lock, so a
    second press, a second tab or a page of before never writes it twice: nothing left — refused; another sum than the page showed
    (`expect`) — refused, to be seen first. Today in a closed period — refused. Commits."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        period = get_period(conn, period_id)
        if period is None:
            raise SplitError("Такого закрытого периода нет.")
        late = points_late(conn, period_id)
        if not late:
            raise SplitError("Уже учтено: разницы по начислениям точкам за этот период нет, вторая корректировка не создана.")
        amount = late[0]["amount"]
        try:
            same = abs(float(str(expect)) - amount) < CENT
        except ValueError:
            same = False
        if not same:
            raise SplitError("Сумма изменилась, пока страница была открыта: сейчас %s. Ничего не записано — проверьте сумму и нажмите ещё раз."
                             % _signed(amount))
        day = check_day(now[:10])
        shut = finance.closed_period(conn, day)
        if shut:
            raise SplitError("Сегодня (%s) входит в закрытый период %s–%s: корректировку поставить некуда. Нажмите, когда начнётся открытый день."
                             % (_ru_day(day), _ru_day(shut["start"]), _ru_day(shut["end"])))
        span = "%s–%s" % (_ru_day(period["start"]), _ru_day(period["end"]))
        reason = ("Доначислено точкам за закрытый период %s" if amount > 0 else "Снято начисление точкам за закрытый период %s") % span
        cur = conn.execute("INSERT INTO finance_split_adjust (day, account, amount, reason, period_id, author, created_at) VALUES (?,?,?,?,?,?,?)",
                           (day, POINTS_LATE, -amount, reason, period["id"], author, now))
        _event(conn, now, author, "split", cur.lastrowid, "adjust", "Корректировка %s · точкам · %s" % (day, _signed(amount)) + " · " + reason)
        _audit(conn, now, author, "points_late_counted", {"amount": amount, "day": day, "period_id": period["id"], "reason": reason})
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return {"id": cur.lastrowid, "amount": amount, "day": day}


def _signed(amount: float) -> str:
    return ("−" if amount < 0 else "") + _money(abs(amount))


def points_shown(conn, start: str, end: str) -> dict:
    """What «Дашборд» shows as accrued to the points instead of the ledger of today: {"saved": {day of a period closed with the accrual:
    the sum saved at its closing}, "late": {day: the corrections «Доначислено точкам» of the day}} — as compute counts these days."""
    saved: Dict[str, float] = {}
    batches = _imports_of(conn, start, end)
    for p in periods(conn):
        if p["start"] > end or p["end"] < start:
            continue
        kept = closed_points(conn, p["id"])
        if kept is None:
            continue
        day, last = date.fromisoformat(max(p["start"], start)), min(p["end"], end)
        while day.isoformat() <= last:
            if _late_day(day.isoformat(), batches):
                saved[day.isoformat()] = kept.get(day.isoformat(), 0.0)
            day += timedelta(days=1)
    late: Dict[str, float] = {}
    for a in list_points_late(conn, start, end):
        late[a["day"]] = round(late.get(a["day"], 0.0) - a["amount"], 2)
    return {"saved": saved, "late": late}


def points_shift(conn, start: str, end: str) -> Dict[str, float]:
    """{day: how much «Начислено точкам» differs from the ledger of today}: a day of a closed period — the sum saved at its closing less
    the ledger now, a day of a correction «Доначислено точкам» — its sum. Empty: the ledger is shown as it is (nothing more is counted)."""
    shown = points_shown(conn, start, end)
    out: Dict[str, float] = {}
    if shown["saved"]:
        from . import point_payouts
        ledger = points_accrued(point_payouts.ledger_report(conn, start, end, "9999-12-31"))
        out = {day: round(v - ledger.get(day, 0.0), 2) for day, v in shown["saved"].items()}
    for day, v in shown["late"].items():
        out[day] = round(out.get(day, 0.0) + v, 2)
    return {day: v for day, v in out.items() if abs(v) >= CENT}


def points_as_closed(conn, start: str, end: str) -> Optional[float]:
    """«Начислено точкам» of days that all lie in closed periods: what these were closed with, and the corrections of the days. None: a day
    is open, or its period was closed before the accrual was counted."""
    shown = points_shown(conn, start, end)
    if len(shown["saved"]) != (date.fromisoformat(end) - date.fromisoformat(start)).days + 1:
        return None
    return round(sum(shown["saved"].values()) + sum(shown["late"].values()), 2)


def points_apart(conn, start: str, end: str, shift: Optional[Dict[str, float]] = None) -> Optional[dict]:
    """The line «доначислено после закрытия» under a table by the points (the saved count knows no points, so the table keeps the ledger of
    today): {"since": accrued since the closing for the closed days of start..end, "late": the corrections of these days, "periods":
    [{"start", "end", "counted": [{"day", "amount"}], "left": not counted yet}]}. None: nothing
    was accrued since a closing and no correction lies on these days."""
    shift = points_shift(conn, start, end) if shift is None else {d: v for d, v in shift.items() if start <= d <= end}
    if not shift:
        return None
    late = sum(-a["amount"] for a in list_points_late(conn, start, end))
    left = {p["id"]: p["amount"] for p in points_late(conn)}
    found = []
    for p in sorted(periods(conn), key=lambda p: p["start"]):
        if p["start"] <= end and p["end"] >= start:
            counted = [{"day": a["day"], "amount": -a["amount"]} for a in list_points_late(conn, period_id=p["id"])]
            if counted or p["id"] in left:
                found.append({"start": p["start"], "end": p["end"], "counted": counted, "left": left.get(p["id"], 0.0)})
    return {"since": round(late - sum(shift.values()), 2), "late": round(late, 2), "periods": found}


# ---- the imports (periods checked by the owner) ----------------------------------------------------------------------------------------

def imports(conn) -> List[dict]:
    return [{"id": r[0], "title": r[1], "start": r[2], "end": r[3], "verified": r[4], "hand": {int(k): v for k, v in json.loads(r[5]).items()},
             "author": r[6], "created_at": r[7], "rows": r[8]}
            for r in conn.execute("SELECT i.id, i.title, i.start_day, i.end_day, i.verified, i.hand_json, i.author, i.created_at, "
                                  "(SELECT COUNT(*) FROM finance_verified_row v WHERE v.batch_id = i.id) FROM finance_import i "
                                  "WHERE i.deleted_at = '' ORDER BY i.start_day")]


def get_import(conn, batch_id: int) -> dict:
    row = conn.execute("SELECT id, title, start_day, end_day, verified, hand_json, report_json, author, created_at FROM finance_import "
                       "WHERE id = ? AND deleted_at = ''", (batch_id,)).fetchone()
    if row is None:
        raise SplitError("Такого импорта нет (или он отменён).")
    return {"id": row[0], "title": row[1], "start": row[2], "end": row[3], "verified": row[4],
            "hand": {int(k): v for k, v in json.loads(row[5]).items()}, "report": json.loads(row[6]), "author": row[7], "created_at": row[8]}


def verified_rows(conn, batch_id: int, limit: int = 0) -> List[dict]:
    names = ("line", "day", "account", "brand", "size", "model", "qty", "sum_mim", "sum_sale", "profit", "point", "code", "result",
             "sold_qty", "pay_qty")
    query = "SELECT %s FROM finance_verified_row WHERE batch_id = ? ORDER BY line" % ", ".join(names)
    return [dict(zip(names, r)) for r in conn.execute(query + (" LIMIT %d" % limit if limit else ""), (batch_id,))]


def _batches_in(conn, start: str, end: str) -> List[dict]:
    """The imports of the period; one that lies in it only partly cannot be counted (its «на руках» is a lump sum of the whole)."""
    found = [b for b in imports(conn) if b["start"] <= end and b["end"] >= start]
    for b in found:
        if b["start"] < start or b["end"] > end:
            raise SplitError("Период частично захватывает проверенный период %s–%s (импорт). Выберите период, который включает его целиком "
                             "или не задевает его." % (_ru_day(b["start"]), _ru_day(b["end"])))
    return found


# ---- the panel's own data (the days outside an import) ---------------------------------------------------------------------------------

def _order_labels(conn, order_ids: Iterable[int]) -> Dict[int, str]:
    """The channel of each order: the one chosen by hand on the card («Канал», order_card.sale_channel; the owner 2026-12-04), else a
    channel of the settings whose «Откуда» is the order's («Сайт»: «Каталог клиента»; the owner 2026-12-03), else «Аккаунт» as the
    table «Заказы» writes it (order_sheet.account_label); none of them and no chat of Avito — by «Откуда» (the owner 2026-12-08:
    «B2B», «Сайт», «Точки», «Офис»; _source_label). The catalog, the site and the bot go by «Откуда» before the signature and a chat
    (the owner 2026-12-22: «B2B», «Сайт», «Бот»; SOURCE_FIRST)."""
    from . import order_sheet
    by_source = {r[1]: r[0] for r in conn.execute("SELECT label, source FROM split_channel WHERE source != ''")}
    by_id = {r[0]: r[1] for r in conn.execute("SELECT id, label FROM split_channel")}
    by_role = _source_label(conn)
    out = {}
    for order_id in sorted(set(order_ids)):
        row = conn.execute("SELECT id, responsible, source, sale_channel FROM order_card WHERE id = ?", (order_id,)).fetchone()
        if row and by_id.get(row[3]):
            out[order_id] = by_id[row[3]]
            continue
        if row and by_source.get(row[2]):
            out[order_id] = by_source[row[2]]
            continue
        if row and row[2] in SOURCE_FIRST and by_role(row[2]):    # the catalog, the site, the bot: by «Откуда» (the owner 2026-12-22)
            out[order_id] = by_role(row[2])
            continue
        label = order_sheet.account_label(conn, {"id": row[0], "responsible": row[1]}) if row else ""
        if not label and row and not _has_chat(conn, row[0]):
            label = by_role(row[2])                   # no chat, no signature: by «Откуда» (the owner 2026-12-08); none — «без аккаунта»
        out[order_id] = label
    return out


def _has_chat(conn, order_id) -> bool:
    """An order of an Avito chat or call: its channel is its account's (its account without a label: «без аккаунта», as before)."""
    return bool(conn.execute("SELECT 1 FROM avito_chat WHERE order_id = ? LIMIT 1", (order_id,)).fetchone()
                or conn.execute("SELECT 1 FROM avito_call WHERE order_id = ? LIMIT 1", (order_id,)).fetchone()
                or conn.execute("SELECT 1 FROM order_card WHERE id = ? AND COALESCE(avito_chat, '') != ''", (order_id,)).fetchone())


def _source_label(conn):
    """«Откуда» → the channel an order without a chat counts in (ensure_auto_channels; «Сайт» — the channel «Сайт»)."""
    auto = auto_channels(conn)
    by_id = {r[0]: r[1] for r in conn.execute("SELECT id, label FROM split_channel")}
    site = conn.execute("SELECT label FROM split_channel WHERE kind = 'site' ORDER BY position, id LIMIT 1").fetchone()

    def label(source) -> str:
        if source == "site":
            return site[0] if site else ""
        return by_id.get(auto.get(SOURCE_ROLE.get(source or "", "office")), "")
    return label


def panel_data(conn, start: str, end: str, skip) -> dict:
    """{"accounts": {label: {"sold", "pay", "revenue", "profit"}}, "points": {point: pay tyres}} of the panel for the days of the period
    `skip(day)` is False for: the sales (not reversed; the profit = the margin of the analytics, order_report) and the tyres the points
    are paid for (order_report.build: one issue a chain, refused ones too)."""
    from . import connections, order_report, sales as sales_store
    accounts: Dict[str, dict] = {}
    points: Dict[str, int] = {}

    def line(label: str) -> dict:
        return accounts.setdefault(label or "без аккаунта", {"sold": 0, "pay": 0, "revenue": 0.0, "profit": 0.0, "by_day": {}})
    rows = [r for r in order_report._counted(conn, sales_store.list_sales(conn, start, end)) if not skip(r["day"])]
    orders_of = {r["id"]: order_report._order_id(r["note"]) for r in rows if r["source"] == "order"}
    labels = _order_labels(conn, [o for o in orders_of.values() if o])
    for r in rows:
        order_id = orders_of.get(r["id"])
        label = labels.get(order_id, "") if order_id else (connections.get_sheet_label(conn, r["account_id"]) if r["account_id"] else "")
        got = line(label)
        got["sold"] += int(r["pieces"])
        got["revenue"] += float(r["sale_total"])
        got["profit"] += float(r["margin_total"])
        got["by_day"][r["day"]] = got["by_day"].get(r["day"], 0.0) + float(r["margin_total"])     # the shares of the day of the sale
    report = order_report.build(conn, start, end)
    names = {}
    for key, entries in report["payouts"].items():
        if key[0] == "id" and key[1] not in names:
            found = conn.execute("SELECT name FROM point WHERE id = ?", (key[1],)).fetchone()
            names[key[1]] = found[0] if found else ""
        point = names.get(key[1], "") if key[0] == "id" else str(key[1])
        pay = [(e, e.get("order")) for e in entries if not skip(e["day"]) and e.get("issue_pieces")]
        more = _order_labels(conn, [o for _, o in pay if o and o not in labels])
        labels.update(more)
        for e, order_id in pay:
            line(labels.get(order_id, "") if order_id else "")["pay"] += int(e["issue_pieces"])
            points[point or "точка не указана"] = points.get(point or "точка не указана", 0) + int(e["issue_pieces"])
    return {"accounts": accounts, "points": points, "report": report}


def _receipts_by_login(conn, start: str, end: str, skip) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for day, receiver, amount in conn.execute("SELECT day, receiver, amount FROM finance_card_receipt WHERE deleted_at = '' AND day BETWEEN ? AND ?",
                                              (start, end)):
        if not skip(day):
            out[receiver] = out.get(receiver, 0.0) + float(amount)
    return out


# ---- the points' accrual as an expense (the owner 2026-12-07, the audit of 01–07.12) -----------------------------------------------------
# What «Выплаты точкам» owes the points for the days (order_report.build: the issue 75 ₽ a tyre, the bonuses, the KPI, the office's
# corrections — on the day of the chain's result) is an expense «Точкам» before the split by itself, shared by the tyres the points are
# paid for. Not on the days of an import (the file holds its own «Выплата точкам») or before point_payouts.LEDGER_FROM (settled before the
# panel kept it). A closed period keeps its count as it was closed (a correction of a later period fixes it): closed with the accrual —
# the accrual of its days is the one saved at the closing (closed_points; the coordinator for the owner 2026-12-26: a count of a closed
# period anew dropped it — the net grew by the points' accrual on every page that counts the days); closed before the
# accrual was counted (no «points_auto» in its result) — none, its «Выплата точкам» of «Расходы» stays. On the days it is counted
# a row «Выплата точкам» typed in «Расходы» is that very accrual again: it is left out (listed, never deleted); a correction of a point is
# made in «Выплаты точкам». Other rows shared as the points' (another article) stay as they are.

AUTO_POINTS_ARTICLE = "Точкам (начислено в «Пунктах выдачи»)"


def points_accrued(report: dict) -> Dict[str, float]:
    """day → what the points earn on it by the report (order_report.build of the days): each order's issue and bonuses, the KPI premiums,
    the corrections — together the report's total «fee» (= «Выплаты точкам» of the same days)."""
    out: Dict[str, float] = {}

    def add(day: str, amount: float) -> None:
        out[day] = out.get(day, 0.0) + float(amount or 0.0)
    for entries in report.get("payouts", {}).values():
        for e in entries:
            add(e["day"], e.get("issue", 0.0) + e.get("handoff", 0.0) + e.get("oth", 0.0))
    for found in (report.get("kpi") or {}).get("premiums", {}).values():
        for p in found:
            add(p["day"], p["fee"])
    for found in report.get("adjust", {}).values():
        for a in found:
            add(a["day"], a["adj"])
    return {d: round(v, 2) for d, v in out.items()}


def closed_points(conn, period_id: int) -> Optional[Dict[str, float]]:
    """day → the points' accrual a closed period was closed with (the rows «auto» of its saved result); None: the period was closed
    before the accrual was counted (its result has no «points_auto») or cannot be read — its count has no accrual, as it was."""
    row = conn.execute("SELECT result_json FROM finance_period WHERE id = ?", (period_id,)).fetchone()
    try:
        result = json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        result = None
    if not isinstance(result, dict) or "points_auto" not in result:
        return None
    out: Dict[str, float] = {}
    for line in result.get("expenses") or []:
        if isinstance(line, dict) and line.get("auto") and line.get("article") == AUTO_POINTS_ARTICLE and line.get("day"):
            out[str(line["day"])] = round(out.get(str(line["day"]), 0.0) + float(line.get("amount") or 0.0), 2)
    return out


def period_expenses(conn, start: str, end: str, inside, report: Optional[dict] = None) -> dict:
    """The expenses «Раздел прибыли», «Дашборд», «Отчёт за период» and the ДДС check count for the days — the one place they are taken:
    {"rows": the rows of «Расходы» counted (finance.list_expenses' fields) + one row a day of the points' accrual (auto=True,
    split_to = points), "ignored": the rows of an import's days not in its file, "replaced": the rows «Выплата точкам» left out (see
    above), "auto_total": the accrual counted}. `inside(day)`: the import of the day or None; `report`: order_report.build of the days."""
    from . import point_payouts

    kept: Dict[int, Optional[Dict[str, float]]] = {}                 # a closed period → the accrual saved at its closing, by the day

    def saved(day: str) -> Optional[Dict[str, float]]:
        """The accrual a closed period of the day was closed with; None: the day is open."""
        period = finance.closed_period(conn, day)
        if period is None:
            return None
        if period["id"] not in kept:
            kept[period["id"]] = closed_points(conn, period["id"])
        return kept[period["id"]] or {}

    def closed_with(day: str) -> bool:
        """The day lies in a period closed with the accrual counted (its saved rows are taken, never the ledger's of today)."""
        period = finance.closed_period(conn, day)
        return period is not None and saved(day) is not None and kept[period["id"]] is not None

    def auto(day: str) -> bool:
        if day < point_payouts.LEDGER_FROM or inside(day) is not None:
            return False
        return finance.closed_period(conn, day) is None or closed_with(day)

    def auto_row(day: str, amount: float) -> dict:
        return {"id": None, "day": day, "article": AUTO_POINTS_ARTICLE, "amount": amount,
                "comment": "выдача, бонусы, KPI и корректировки точек за день — считается само", "author": "", "created_at": "",
                "updated_at": "", "split_to": SPLIT_POINTS, "payer": None, "batch_id": None, "wallet": "", "order_id": None,
                "file_id": None, "auto": True}
    rows, ignored, replaced = [], [], []
    for e in finance.list_expenses(conn, start, end):
        batch = inside(e["day"])
        if batch is not None and e["batch_id"] != batch:
            ignored.append(e)
            continue
        if e["article"] == POINTS_ARTICLE and auto(e["day"]):
            replaced.append(e)
            continue
        rows.append(e)
    # the accrual as «Выплаты точкам» keeps it (point_payouts.ledger_report, the review 2026-12-07): an order sold in parts in two periods
    # has its whole sum on the day of its first sale, once — the count of the days alone (`report`) would put a part in each period and
    # a sum the office set in both. `report` (order_report.build of the days) is the callers' for the tyres the points are paid for.
    ledger = point_payouts.ledger_report(conn, start, end, "9999-12-31")
    total = 0.0
    for day, amount in sorted(points_accrued(ledger).items()):
        if start <= day <= end and abs(amount) >= CENT and auto(day) and not closed_with(day):
            total += amount
            rows.append(auto_row(day, amount))
    # the days of a period closed with the accrual: the rows saved at its closing, as they were (once: the ledger's are skipped above)
    for period in periods(conn):
        if period["start"] <= end and period["end"] >= start:
            if period["id"] not in kept:
                kept[period["id"]] = closed_points(conn, period["id"])
            for day, amount in sorted((kept[period["id"]] or {}).items()):
                if start <= day <= end and abs(amount) >= CENT and auto(day):
                    total += amount
                    rows.append(auto_row(day, amount))
    # «Доначислено точкам за закрытый период» (count_points_late): an expense of its own day, not «auto» — neither the accrual of the day
    # (`auto_total`) nor what closed_points reads of a saved result: the next closed period is compared with its own accrual only
    for a in list_points_late(conn, start, end):
        rows.append(dict(auto_row(a["day"], round(-a["amount"], 2)), comment=a["reason"], author=a["author"], auto=False))
    # «Бонусы B2B-клиентам» (the owner 2026-12-25, «Да, ОК»): a bonus of «Программы (KPI)» given to a client's bonus balance is our expense
    # on the day it was given — one row a day; an award undone — no row. Never income in ДДС (b2b_kpi keeps its own ledger); its write-off
    # into an order adds nothing (counted once). The days of an import and of a closed period keep it too: the file of an import does not
    # hold it, and in a closed period nothing is given, written off or undone (b2b_kpi refuses). No program — no row: as before.
    try:
        from . import b2b_kpi
        bonuses = b2b_kpi.bonus_by_day(conn, start, end)
    except Exception:                    # noqa: BLE001 - a base without the table: as before
        bonuses = {}
    for day, amount in sorted(bonuses.items()):
        if abs(amount) >= CENT:
            rows.append({"id": None, "day": day, "article": b2b_kpi.EXPENSE_ARTICLE, "amount": amount,
                         "comment": "бонусы программ KPI, начисленные B2B-клиентам за день — считается само", "author": "", "created_at": "",
                         "updated_at": "", "split_to": "", "payer": None, "batch_id": None, "wallet": "", "order_id": None,
                         "file_id": None, "auto": True})
    return {"rows": rows, "ignored": ignored, "replaced": replaced, "auto_total": round(total, 2)}


# ---- the count --------------------------------------------------------------------------------------------------------------------------

def check_period(start, end) -> Tuple[str, str]:
    start, end = check_day(start), check_day(end)
    if start > end:
        start, end = end, start
    return start, end


def _ratio(total: float, part: float, whole: float, n_equal: int) -> float:
    if whole:
        return total * part / whole
    return total / n_equal if n_equal else 0.0


def compute(conn, start: str, end: str) -> dict:
    """The split of the period (see the module). Every sum in rubles rounded to kopecks."""
    start, end = check_period(start, end)
    data = settings(conn)
    names = member_names(conn, data)
    batches = _batches_in(conn, start, end)

    def inside(day: str) -> Optional[int]:
        for b in batches:
            if b["start"] <= day <= b["end"]:
                return b["id"]
        return None
    order = [a["label"] for a in data["accounts"]]
    conf_of = {c["label"]: c for c in data["channels"]}
    accounts: Dict[str, dict] = {}
    # the net profit of a channel by the version of its shares in force on the day (the owner 2026-12-03): {label: {version id: ₽}};
    # None — a channel without shares
    parts: Dict[str, Dict[Optional[int], float]] = {}

    def version(label: str, day: str) -> Optional[int]:
        """The version in force on the day; a day before the first version of the channel takes the first one (a channel added inside an
        open period: its days before the shares were set are shared by them; a closed period is never counted again)."""
        versions = conf_of[label]["versions"] if label in conf_of else []
        found = versions[0]["id"] if versions else None
        for v in versions:
            if v["from"] <= day:
                found = v["id"]
        return found

    def put(label: str, day: str, amount: float) -> None:
        got = parts.setdefault(label, {})
        key = version(label, day)
        got[key] = got.get(key, 0.0) + amount

    def acc(label: str) -> dict:
        label = account_of(data, label)
        if label not in accounts:
            conf = conf_of.get(label)
            accounts[label] = {"label": label, "kind": conf["kind"] if conf else "avito", "sold": 0, "pay": 0, "revenue": 0.0, "profit": 0.0,
                               "own": 0.0, "points": 0.0, "common": 0.0, "adjust": 0.0, "net": 0.0, "from_file": False, "from_panel": False}
        return accounts[label]
    auto_ids = set(data.get("auto_made") or [])
    for label in order:                                          # a hidden channel, «Офис», «Точки», «B2B»: only when the period has something of it
        if not conf_of[label]["hidden"] and conf_of[label]["id"] not in auto_ids:
            acc(label)
    notes: List[str] = []
    for b in batches:
        for r in conn.execute("SELECT account, sold_qty, pay_qty, sum_sale, profit, result, day FROM finance_verified_row WHERE batch_id = ?",
                              (b["id"],)):
            got = acc(r[0])
            got["from_file"] = True
            got["sold"] += int(r[1])
            got["pay"] += int(r[2])
            if r[5] == SOLD_RESULT:
                got["revenue"] += float(r[3])
                got["profit"] += float(r[4])
                put(got["label"], r[6], float(r[4]))
    panel = panel_data(conn, start, end, lambda day: inside(day) is not None)
    for label, got in panel["accounts"].items():
        mine = acc(label)
        mine["from_panel"] = True
        for k in ("sold", "pay", "revenue", "profit"):
            mine[k] += got[k]
        for day, profit in (got.get("by_day") or {end: got["profit"]}).items():
            put(mine["label"], day, profit)
    # the expenses: an import's own on its days, the panel's on the others, the points' accrual by itself (period_expenses)
    taken = period_expenses(conn, start, end, inside, panel.get("report"))
    expenses, ignored, replaced = taken["rows"], taken["ignored"], taken["replaced"]
    if replaced:
        notes.append("Начисления точкам за дни периода посчитаны сами из раздела «Выплаты точкам» (%s); записи «%s» в «Расходах» за эти дни не "
                     "учтены, чтобы не считать дважды (%s): исправить начисление точке — корректировкой в разделе «Выплаты точкам»."
                     % (_money(taken["auto_total"]), POINTS_ARTICLE, _money(sum(e["amount"] for e in replaced))))
    points_total = common_total = 0.0
    lines = []
    for e in sorted(expenses, key=lambda x: (x["day"], x["id"] or 0)):            # the accrual of a day (id None) first
        kind, label = target(e, data)
        line = {"id": e["id"], "day": e["day"], "article": e["article"], "amount": e["amount"], "comment": e["comment"], "kind": kind,
                "account": "", "payer": e["payer"], "payer_name": _member_label(names, e["payer"]), "batch_id": e["batch_id"],
                "wallet": e.get("wallet") or "", "auto": bool(e.get("auto"))}
        if kind == "account":
            got = acc(label)
            line["account"] = got["label"]
            got["own"] += e["amount"]
            put(got["label"], e["day"], -e["amount"])
        elif kind == SPLIT_POINTS:
            points_total += e["amount"]
        else:
            common_total += e["amount"]
        lines.append(line)
    for a in list_adjusts(conn, start, end):
        got = acc(a["account"])
        got["adjust"] += a["amount"]
        put(got["label"], a["day"], a["amount"])
    sold_all = sum(a["sold"] for a in accounts.values())
    pay_all = sum(a["pay"] for a in accounts.values())
    shared = [a for a in accounts.values()]
    if points_total and not pay_all:
        notes.append("Нет шин, за которые платим точкам: выплаты точкам разделены %s." % ("по проданным шинам" if sold_all else "поровну"))
    if common_total and not sold_all:
        notes.append("Нет проданных шин: общие расходы разделены поровну между аккаунтами.")
    for a in shared:
        if pay_all:
            a["points"] = points_total * a["pay"] / pay_all
        else:
            a["points"] = _ratio(points_total, a["sold"], sold_all, len(shared))
        a["common"] = _ratio(common_total, a["sold"], sold_all, len(shared))
        a["net"] = a["profit"] - a["own"] - a["points"] - a["common"] + a["adjust"]
    for line in lines:                                           # a shared expense lies on its day in each channel, by the channel's part
        if line["kind"] not in (SPLIT_POINTS, SPLIT_COMMON):
            continue
        for a in shared:
            if line["kind"] == SPLIT_POINTS:
                piece = line["amount"] * a["pay"] / pay_all if pay_all else _ratio(line["amount"], a["sold"], sold_all, len(shared))
            else:
                piece = _ratio(line["amount"], a["sold"], sold_all, len(shared))
            put(a["label"], line["day"], -piece)
    problems, no_shares = [], []
    for a in shared:
        conf = conf_of.get(a["label"])
        versions = {v["id"]: v for v in conf["versions"]} if conf else {}
        used = [k for k, v in parts.get(a["label"], {}).items() if abs(v) >= CENT]
        if not used:                                             # nothing to share: the shares in force at the end of the period
            used = [version(a["label"], end)] if versions else []
        a["slices"] = sorted(([{"version": k, "from": versions[k]["from"] if k in versions else None,
                                "shares": dict(versions[k]["shares"]) if k in versions else {},
                                "net": parts.get(a["label"], {}).get(k, 0.0)} for k in used]), key=lambda x: x["from"] or "")
        if len(a["slices"]) == 1:
            a["slices"][0]["net"] = a["net"]                     # one version: the whole net profit (as it always was)
        a["shares"] = dict(a["slices"][0]["shares"]) if len(a["slices"]) == 1 else {}
        a["versions"] = [{"from": x["from"], "shares": x["shares"], "net": round(x["net"], 2)} for x in a["slices"]] if len(a["slices"]) > 1 else []
        if not versions:
            no_shares.append({"label": a["label"], "net": round(a["net"], 2)})
            problems.append("Канал «%s» без долей в настройках раздела: его прибыль %s никому не распределена." % (a["label"], _money(a["net"])))
            continue
        for x in a["slices"]:
            if abs(sum(x["shares"].values()) - 100) > 0.01:
                problems.append("Канал «%s»: доли %s не дают 100 %%." % (a["label"], ("с " + _ru_day(x["from"])) if x["from"] else "с начала"))
    # the participants. «Откуда деньги» of an expense (finance_ledger, a wallet): his own money («m:<id>») is paid back to him in full;
    # the money given to him for the expenses («a:<id>») is spent of what its givers gave him; the points' cash, the supplier: nobody's.
    # A row without a wallet (before the wallets) is counted as it always was: «Кто платил» is paid back, and what its payer paid is
    # what he spent of the money he gave (the old rule of «Выдано на расходы»).
    from . import finance_ledger
    # The owner 2026-12-16: a participant (not the holder) who paid an expense from his own wallet paid it from the money he took on the
    # card — it lessens his «на руках» first; only what is above them is «вернуть расходы» (the same as money_cash.debtors: from the start
    # of the counting, never a row of an import or a closed period). The result is the same number: share + back − hand.
    from . import money_cash
    cash_start = money_cash.settings(conn)["start"]
    holder_ids = {m["id"] for m in data["members"] if m["role"] == "holder"}
    card_ids = {e["id"] for e in money_cash.card_expenses(conn, {m["id"] for m in data["members"]} - holder_ids, max(start, cash_start), end)}
    paid = {m["id"]: 0.0 for m in data["members"]}
    own: Dict[int, float] = {}
    card_spent: Dict[int, float] = {}
    adv_spent: Dict[int, float] = {}
    for line in lines:
        wallet = line["wallet"]
        if not wallet:
            if line["payer"]:
                paid[line["payer"]] = paid.get(line["payer"], 0.0) + line["amount"]
        elif wallet.startswith(finance_ledger.OWN):
            who = finance_ledger.member_of(wallet)
            own[who] = own.get(who, 0.0) + line["amount"]
            if line["id"] in card_ids and not line["batch_id"] and inside(line["day"]) is None:
                card_spent[who] = card_spent.get(who, 0.0) + line["amount"]
        elif wallet.startswith(finance_ledger.GIVEN):
            who = finance_ledger.member_of(wallet)
            adv_spent[who] = adv_spent.get(who, 0.0) + line["amount"]
    advances = []
    for adv in list_advances(conn, start, end):
        batch = inside(adv["day"])
        if batch is not None and adv["batch_id"] != batch:
            ignored.append(dict(adv, article="Выдано на расходы"))
            continue
        advances.append(adv)
    given: Dict[int, float] = {}
    to_holder: Dict[int, Dict[int, float]] = {}
    given_to: Dict[int, float] = {}
    for adv in advances:
        given[adv["giver"]] = given.get(adv["giver"], 0.0) + adv["amount"]
        to_holder.setdefault(adv["giver"], {})[adv["holder"]] = to_holder.setdefault(adv["giver"], {}).get(adv["holder"], 0.0) + adv["amount"]
        given_to[adv["holder"]] = given_to.get(adv["holder"], 0.0) + adv["amount"]
    # by the pair «who gave — who got»: a row of before with «Кто платил» = the giver spends his money at each holder by what he gave
    # him (the old rule); what a holder paid from «выданные» is spent of what is left to him, by giver; more than that is his own money
    legacy = {g: min(paid.get(g, 0.0), total) for g, total in given.items()}
    rest = {(g, h): amount - legacy[g] * amount / given[g] for g, holders in to_holder.items() for h, amount in holders.items()}
    spent_pair: Dict[Tuple[int, int], float] = {}
    for holder, spent in sorted(adv_spent.items()):
        avail = sum(v for (g, h), v in rest.items() if h == holder)
        if spent > avail + CENT:
            notes.append("%s: из выданных на расходы оплачено %s, а оставалось выданных за период %s — разница %s считается его своими "
                         "деньгами." % (_member_label(names, holder), _money(spent), _money(avail), _money(spent - avail)))
            own[holder] = own.get(holder, 0.0) + spent - avail
            spent = avail
        for (g, h), v in rest.items():
            if h == holder and avail:
                spent_pair[(g, h)] = spent * v / avail
    back = dict(paid)
    for who, amount in own.items():
        back[who] = back.get(who, 0.0) + amount
        paid[who] = paid.get(who, 0.0) + amount                          # «платил»: his own money, old rows and wallets alike
    left_lines = []
    for giver, total in given.items():
        lefts = {h: max(0.0, rest[(giver, h)] - spent_pair.get((giver, h), 0.0)) for h in to_holder[giver]}
        used = sum(spent_pair.get((giver, h), 0.0) for h in to_holder[giver])
        left = sum(lefts.values())
        back[giver] = back.get(giver, 0.0) + used + left
        left_lines.append({"giver": giver, "given": total, "spent": min(total, legacy[giver] + used), "left": left, "holders": lefts})
        for holder, part in lefts.items():
            if part:
                back[holder] = back.get(holder, 0.0) - part
    hand = {m["id"]: 0.0 for m in data["members"]}
    by_login = _receipts_by_login(conn, start, end, lambda day: inside(day) is not None)
    # «на руках» = taken on the card − handed over to Касса («Сдал в кассу», the owner 2026-12-15: no double count); the card of the
    # holder of the assets is Касса itself, never on his hands (a closed period keeps its count: finance_period)
    for login, amount in money_cash.handed_by_login(conn, start, end, lambda day: inside(day) is not None).items():
        by_login[login] = by_login.get(login, 0.0) - amount
    from . import money_refund                               # «Вернули клиенту» by himself (2026-12-16): no longer on his hands
    for login, amount in money_refund.by_receiver(conn, start, end, lambda day: inside(day) is not None).items():
        by_login[login] = by_login.get(login, 0.0) - amount
    holders = {m["id"] for m in data["members"] if m["role"] == "holder"}
    login_owner = {}
    for m in data["members"]:
        for login in m["logins"]:
            login_owner.setdefault(login, m["id"])
    unowned = 0.0
    from . import finance_recipients                        # «Получатели денег»: a merged receiver, a wallet kept there (2026-12-12)
    rc = finance_recipients.context(conn)
    for login, amount in by_login.items():
        member = finance_recipients.member_of(login, login_owner, rc["kept"], rc["resolved"])
        if member is None and finance_recipients.member_of(login, login_owner, rc["kept"], rc["resolved"], rc["auto"]) is not None:
            member = "elsewhere"                             # the wallet by the kind (a point, a B2B partner): never on a participant's hands
        if isinstance(member, int) and member in holders:
            continue                                         # the holder's card is Касса
        if isinstance(member, int):
            hand[member] = hand.get(member, 0.0) + amount
        elif member is None:
            unowned += amount
    if unowned >= CENT:
        notes.append("«Получено на карту» пользователями, не привязанными к участникам: %s — не учтено в «На руках»." % _money(unowned))
    card_cover: Dict[str, float] = {}                        # kept in a closed period: what of the hands its expenses took (money_cash)
    for who, spent in card_spent.items():                    # his expenses from the card money: «на руках» first, the rest «вернуть»
        covered = min(spent, max(hand.get(who, 0.0), 0.0))
        if covered >= CENT:
            card_cover[str(who)] = round(covered, 2)
            hand[who] = hand.get(who, 0.0) - covered
            back[who] = back.get(who, 0.0) - covered
            notes.append("%s: расходы из денег, принятых на карту, %s — уменьшили «на руках» на %s%s." % (
                _member_label(names, who), _money(spent), _money(covered),
                (", остальное %s — в «вернуть расходы»" % _money(spent - covered)) if spent - covered >= CENT else ""))
    for b in batches:
        for member_id, amount in b["hand"].items():
            hand[member_id] = hand.get(member_id, 0.0) + float(amount)
    people = []
    ids = [m["id"] for m in data["members"]] + sorted(set(list(back) + list(hand)) - {m["id"] for m in data["members"]})
    off = {m["id"] for m in data["members"] if not m["active"]}
    for member_id in ids:
        per = {a["label"]: sum(x["net"] * x["shares"].get(member_id, 0.0) / 100.0 for x in a["slices"]) for a in shared}
        share = sum(per.values())
        result = share + back.get(member_id, 0.0) - hand.get(member_id, 0.0)
        if member_id in off and not any(abs(v) >= CENT for v in (share, back.get(member_id, 0.0), hand.get(member_id, 0.0), paid.get(member_id, 0.0))):
            continue                                             # «выключен» and nothing of his in the period
        people.append({"id": member_id, "name": _member_label(names, member_id), "per_account": {k: round(v, 2) for k, v in per.items()},
                       "share": round(share, 2), "back": round(back.get(member_id, 0.0), 2), "paid": round(paid.get(member_id, 0.0), 2),
                       "hand": round(hand.get(member_id, 0.0), 2), "result": round(result, 2), "todo": todo(result)})
    for a in shared:
        if a["versions"]:                                        # several versions in the period: the share of each in the whole
            a["shares"] = {p["id"]: round(p["per_account"].get(a["label"], 0.0) * 100.0 / a["net"], 4) for p in people
                           if a["net"] and p["per_account"].get(a["label"])}
        del a["slices"]
        for k in ("revenue", "profit", "own", "points", "common", "adjust", "net"):
            a[k] = round(a[k], 2)
    ordered = [accounts[l] for l in order if l in accounts] + sorted((a for a in shared if a["label"] not in order), key=lambda a: a["label"])
    if any(a["versions"] for a in ordered):
        notes.append("Доли поменялись внутри периода: " + "; ".join("%s — %s" % (a["label"], "; ".join(
            "%s: %s, прибыль %s" % (("с " + _ru_day(v["from"])) if v["from"] else "с начала", _shares_text(names, v["shares"]), _money(v["net"]))
            for v in a["versions"])) for a in ordered if a["versions"]) + ". Дни до даты делятся по прежним долям, с неё — по новым.")
    total = {k: round(sum(a[k] for a in ordered), 2) for k in ("revenue", "profit", "own", "points", "common", "adjust", "net")}
    total.update(sold=sold_all, pay=pay_all)
    # the drivers' own money spent on the runs (the owner 2026-12-20): given back with the closing, out of Касса; the expense is counted
    # above already, so nobody's share nor result changes (closed: money_cash.closed_refunds)
    # nothing to give back with a period closed already (its own snapshot says what it gave; a debt left goes with the next closing)
    gone = conn.execute("SELECT 1 FROM finance_period WHERE start_day <= ? AND end_day >= ? LIMIT 1", (end, end)).fetchone()
    driver_refund = [] if gone else money_cash.drivers_refund(conn, end)
    return {"start": start, "driver_refund": driver_refund, "end": end, "accounts": ordered, "total": total, "people": people,
            "members": [dict(m, role_name=ROLES[m["role"]]) for m in data["members"]],
            "expenses": lines, "expenses_total": round(sum(l["amount"] for l in lines), 2),
            "by_kind": {"account": round(sum(a["own"] for a in ordered), 2), "points": round(points_total, 2), "common": round(common_total, 2)},
            "advances": [dict(a, giver_name=_member_label(names, a["giver"]), holder_name=_member_label(names, a["holder"])) for a in advances],
            "leftovers": [dict(l, giver_name=_member_label(names, l["giver"]), given=round(l["given"], 2), spent=round(l["spent"], 2),
                               left=round(l["left"], 2), holders={_member_label(names, h): round(v, 2) for h, v in l["holders"].items()})
                          for l in left_lines],
            "ignored": [{"day": e["day"], "article": e.get("article", ""), "amount": e["amount"]} for e in ignored],
            "batches": [{"id": b["id"], "start": b["start"], "end": b["end"], "verified": b["verified"], "title": b["title"]} for b in batches],
            "replaced": [{"day": e["day"], "article": e["article"], "amount": e["amount"]} for e in replaced],
            "points_auto": taken["auto_total"],
            "panel_points": panel["points"], "notes": notes, "problems": problems, "no_shares": no_shares, "card_cover": card_cover,
            "check": round(sum(p["share"] for p in people) - total["net"], 2) if not problems else None}


def todo(result: float) -> str:
    rounded = int(round(abs(result)))
    if result >= 0:
        return "получает из оборота %s ₽" % "{:,}".format(rounded).replace(",", " ")
    return "отдаёт в оборот %s ₽" % "{:,}".format(rounded).replace(",", " ")


def refund_line(r: dict) -> str:
    return "Возместить водителю %s: %s" % (r["name"], _money(r["amount"]))


# ---- closing a period -------------------------------------------------------------------------------------------------------------------

def periods(conn) -> List[dict]:
    return [{"id": r[0], "start": r[1], "end": r[2], "closed_at": r[3], "closed_by": r[4]} for r in conn.execute(
        "SELECT id, start_day, end_day, closed_at, closed_by FROM finance_period ORDER BY start_day DESC")]


def get_period(conn, period_id: int) -> Optional[dict]:
    row = conn.execute("SELECT id, start_day, end_day, result_json, closed_at, closed_by FROM finance_period WHERE id = ?", (period_id,)).fetchone()
    if row is None:
        return None
    return {"id": row[0], "start": row[1], "end": row[2], "result": json.loads(row[3]), "closed_at": row[4], "closed_by": row[5]}


@finance.locked
def close_period(conn, start, end, now: str, author: str, counted: Optional[dict] = None) -> int:
    """Counts the open days start..end and saves the count, both under one write lock: a correction of these days written or undone
    meanwhile (and an import undone) waits — it is in the count or it is refused, never saved in the count and gone after. `counted`:
    compute of these very days made by the caller under the same lock already (not counted twice). The caller commits."""
    start, end = check_period(start, end)
    for p in periods(conn):
        if p["start"] <= end and p["end"] >= start:
            raise SplitError("Период пересекается с закрытым %s–%s." % (_ru_day(p["start"]), _ru_day(p["end"])))
    result = dict(counted) if counted else compute(conn, start, end)
    if result["problems"]:
        raise SplitError("Нельзя закрыть: " + " ".join(result["problems"]))
    if not result["members"]:
        raise SplitError("Нельзя закрыть: в настройках раздела нет участников.")
    result["settings"] = plain(settings(conn))
    cur = conn.execute("INSERT INTO finance_period (start_day, end_day, result_json, closed_at, closed_by) VALUES (?,?,?,?,?)",
                       (start, end, json.dumps(result, ensure_ascii=False), now, author))
    _event(conn, now, author, "split", cur.lastrowid, "close", "Период %s–%s закрыт: %s" % (
        _ru_day(start), _ru_day(end), "; ".join(["%s — %s" % (p["name"], p["todo"]) for p in result["people"]]
                                                + [refund_line(r) for r in result["driver_refund"]])))
    return int(cur.lastrowid)


# ---- the act (.xlsx) --------------------------------------------------------------------------------------------------------------------

def _cell(value):
    """A text of a person (an article, a comment, a name) never becomes a formula of the act."""
    from .export_any import safe_text
    return safe_text(value) if isinstance(value, str) else value


def _pct(value: float) -> float:
    return round(value / 100.0, 6)


def act_xlsx(result: dict, title: str = "") -> bytes:
    """The act of the split as the sheet «Раздел прибыли» of the owner's file: the shares, the profit by accounts, who gets what; and the
    sheet «Расходы». Values, not formulas: it is the count as it was closed."""
    out = io.BytesIO()
    act_book(result, title).save(out)
    return out.getvalue()


def act_book(result: dict, title: str = ""):
    """The workbook of act_xlsx (period_report adds its own sheets to it)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Раздел прибыли"
    bold, head = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
    money, share = '#,##0" ₽";-#,##0" ₽"', "0%"
    accounts = result["accounts"]
    span = "%s–%s" % (_ru_day(result["start"]), _ru_day(result["end"]))
    ws.append([title or "Раздел прибыли %s" % span])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Правило: все расходы вычитаются до раздела; итог = доля прибыли + вернуть расходы − на руках."])
    ws.append([])

    def header(values):
        ws.append(values)
        for cell in ws[ws.max_row]:
            cell.font, cell.fill = bold, head
    def chan(a: dict, prefix: str = "Аккаунт ") -> str:
        return _cell((prefix + a["label"]) if a.get("kind", "avito") == "avito" else a["label"])     # «Сайт», an own channel: its name
    header(["Доли"] + [chan(a) for a in accounts])
    for m in result["members"]:
        ws.append([_cell(m["name"])] + [_pct(a.get("shares", {}).get(m["id"], a.get("shares", {}).get(str(m["id"]), 0.0))) for a in accounts])
        for cell in ws[ws.max_row][1:]:
            cell.number_format = share
    ws.append(["Сумма долей"] + [_pct(sum(float(v) for v in a.get("shares", {}).values())) for a in accounts])
    for cell in ws[ws.max_row][1:]:
        cell.number_format = share
    ws.append([])
    header(["Прибыль по каналам"] + [chan(a) for a in accounts] + ["Всего"])
    total = result["total"]
    for label, key, fmt in (("Продано шин, шт", "sold", "0"), ("Шин, за которые платим точкам, шт", "pay", "0"),
                            ("Валовой доход (прибыль с продаж), ₽", "profit", money), ("− Свои расходы (Авито, подписки), ₽", "own", money),
                            ("− Точки (по шинам к оплате), ₽", "points", money), ("− Прочие общие (по проданным шинам), ₽", "common", money),
                            ("± Корректировки, ₽", "adjust", money), ("Итого чистая прибыль, ₽", "net", money)):
        if key == "adjust" and not total["adjust"]:
            continue
        ws.append([label] + [a[key] for a in accounts] + [total[key]])
        for cell in ws[ws.max_row][1:]:
            cell.number_format = fmt
        if key == "net":
            for cell in ws[ws.max_row]:
                cell.font = bold
    ws.append([])
    header(["Кто"] + [chan(a, "С аккаунта ") for a in accounts] + ["Доля прибыли", "Вернуть расходы", "На руках (переводы клиентов)",
                                                                          "Итог", "Что сделать"])
    for p in result["people"]:
        ws.append([_cell(p["name"])] + [p["per_account"].get(a["label"], 0.0) for a in accounts] + [p["share"], p["back"], p["hand"], p["result"], p["todo"]])
        for cell in ws[ws.max_row][1:-1]:
            cell.number_format = money
    people = result["people"]
    ws.append(["ИТОГО"] + [round(sum(p["per_account"].get(a["label"], 0.0) for p in people), 2) for a in accounts]
              + [round(sum(p[k] for p in people), 2) for k in ("share", "back", "hand", "result")])
    for cell in ws[ws.max_row]:
        cell.font = bold
    for cell in ws[ws.max_row][1:]:
        cell.number_format = money
    for r in result.get("driver_refund") or []:                   # «Возместить водителю» (2026-12-20): from the turnover, beside the split
        ws.append([_cell("Возместить водителю %s (расходы рейсов из своих)" % r["name"]), r["amount"]])
        ws.cell(ws.max_row, 2).number_format = money
    ws.append(["Проверка: доли = чистая прибыль", "ок" if result.get("check") is not None and abs(result["check"]) < 1 else "не сходится"])
    ws.append([])
    for l in result.get("leftovers", []):
        ws.append(["Выдано на расходы: %s дал %s, потрачено %s, осталось %s (%s) — возвращается ему." % (
            l["giver_name"], _money(l["given"]), _money(l["spent"]), _money(l["left"]),
            ", ".join("у %s %s" % (k, _money(v)) for k, v in l["holders"].items()) or "—")])
    ws.append(["«На руках» — переводы клиентов (оборотные деньги): зачитываются в долю."])
    ws.append(["Точкам — %s из оборота." % _money(result["by_kind"]["points"])])
    for note in result.get("notes", []):
        ws.append([note])
    if result.get("closed_at"):
        ws.append(["Период закрыт %s, %s." % (result["closed_at"][:16].replace("T", " "), result.get("closed_by", ""))])
    ws.column_dimensions["A"].width = 44
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 18
    ex = book.create_sheet("Расходы")
    ex.append(["Расходы %s" % span])
    ex["A1"].font = Font(bold=True, size=14)
    ex.append([])
    ex.append(["Дата", "Статья", "Сумма, ₽", "Чей расход", "Кто платил", "Комментарий"])
    for cell in ex[3]:
        cell.font, cell.fill = bold, head
    kinds = {"account": "аккаунт", SPLIT_POINTS: "точки", SPLIT_COMMON: "общий"}
    for e in result["expenses"]:
        ex.append([_ru_day(e["day"]), _cell(e["article"]), e["amount"], _cell(kinds[e["kind"]] + ((" " + e["account"]) if e["account"] else "")),
                   _cell(e["payer_name"] or "из оборота"), _cell(e["comment"])])
        ex.cell(ex.max_row, 3).number_format = money
    ex.append(["", "ИТОГО расходы", result["expenses_total"]])
    ex.cell(ex.max_row, 3).number_format = money
    for cell in ex[ex.max_row]:
        cell.font = bold
    if result.get("advances"):
        ex.append([])
        ex.append(["Выдано на расходы"])
        for a in result["advances"]:
            ex.append([_ru_day(a["day"]), _cell("%s → %s" % (a["giver_name"], a["holder_name"])), a["amount"], "", "", _cell(a["comment"])])
            ex.cell(ex.max_row, 3).number_format = money
    ex.column_dimensions["B"].width = 40
    for col in "CDEF":
        ex.column_dimensions[col].width = 20
    for sheet in (ws, ex):
        for row in sheet.iter_rows():
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=cell.column == 1 and sheet is ws and cell.row > 2)
    return book


# ---- the import of a checked period (the owner's file: «Данные», «Расходы», «Раздел прибыли») ------------------------------------------

SOLD_RESULT = "Продано"
DATA_SHEET, EXPENSE_SHEET, SPLIT_SHEET = "Данные", "Расходы", "Раздел прибыли"
DATA_HEADERS = {"day": "дата", "week": "неделя", "account": "аккаунт", "brand": "бренд", "size": "размер", "model": "модель",
                "qty": "шин, шт", "sum_mim": "сумма мим, ₽", "sum_sale": "сумма продажи, ₽", "profit": "прибыль, ₽", "point": "точка",
                "code": "код", "result": "итог", "sold_qty": "продано, шт", "pay_qty": "платим точке, шт"}
DATA_NEEDED = ("day", "account", "qty", "sum_sale", "profit", "point", "code", "result", "sold_qty", "pay_qty")
PAYER = re.compile(r"^платил\s+(.+)$", re.I)
MAX_IMPORT_ROWS = 5000


def _num(value) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(" ", "").replace(" ", "").replace("₽", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _day(value) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    found = re.match(r"^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})", str(value or ""))
    if found:
        try:
            return date(int(found.group(3)), int(found.group(2)), int(found.group(1))).isoformat()
        except ValueError:
            return ""
    found = re.match(r"^\s*(\d{4})-(\d{2})-(\d{2})", str(value or ""))
    return "-".join(found.groups()) if found else ""


def _txt(value, size: int = 120) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").split())[:size]


def _sheet(book, name: str):
    for ws in book.worksheets:
        if _norm(ws.title) == _norm(name):
            return ws
    return None


def read_checked(data: bytes) -> dict:
    """The owner's file of a checked period: {"rows": [...], "expenses": [...], "payers": [names], "advance": {...} | None,
    "hand": {name: amount}, "accounts": [labels], "start", "end", "warnings": [...]}; SplitError when it cannot be read."""
    from .km_files import TABLE_UNZIP_MAX, unzip_too_big
    if unzip_too_big(data, TABLE_UNZIP_MAX):                                    # before openpyxl (audit 2026-12-23)
        raise SplitError("Файл распаковывается больше чем в 400 МБ: это не таблица выгрузки, файл не принят.")
    try:
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise SplitError("Не удалось прочитать файл: нужен .xlsx с листами «Данные» и «Расходы».")
    try:
        warnings: List[str] = []
        ws = _sheet(book, DATA_SHEET)
        if ws is None:
            raise SplitError("В файле нет листа «Данные».")
        cells = ws.iter_rows(values_only=True)
        columns: Dict[str, int] = {}
        wanted = {v: k for k, v in DATA_HEADERS.items()}
        for _ in range(10):
            head = next(cells, None)
            if head is None:
                break
            found = {wanted[_norm(v)]: i for i, v in enumerate(head) if _norm(v) in wanted}
            if "result" in found and "account" in found:
                columns = found
                break
        missing = [DATA_HEADERS[k] for k in DATA_NEEDED if k not in columns]
        if not columns or missing:
            raise SplitError("Лист «Данные»: нет колонок %s." % ", ".join("«%s»" % m for m in (missing or DATA_NEEDED)))
        rows = []
        for line, values in enumerate(cells, start=2):
            raw = {k: (values[i] if values and i < len(values) else None) for k, i in columns.items()}
            if not _day(raw["day"]) and not _txt(raw["account"]):
                continue                                                 # an empty line or the note under the table
            if len(rows) >= MAX_IMPORT_ROWS:
                raise SplitError("На листе «Данные» больше %d строк." % MAX_IMPORT_ROWS)
            row = {"line": line, "day": _day(raw["day"]), "account": _txt(raw["account"], MAX_NAME)}
            for k in ("brand", "size", "model", "point", "code", "result"):
                row[k] = _txt(raw.get(k), 80)
            for k in ("qty", "sold_qty", "pay_qty"):
                n = _num(raw.get(k))
                row[k] = int(n) if n is not None and n == int(n) and 0 <= n <= 10000 else None
            for k in ("sum_mim", "sum_sale", "profit"):
                n = _num(raw.get(k))
                row[k] = round(n, 4) if n is not None and abs(n) < 1e9 else None
            bad = [DATA_HEADERS[k] for k in ("day", "account", "qty", "sold_qty", "pay_qty") if row[k] in (None, "")]
            if row["result"] == SOLD_RESULT:
                bad += [DATA_HEADERS[k] for k in ("sum_sale", "profit") if row[k] is None]
            if bad:
                raise SplitError("Лист «Данные», строка %d: нет значения %s (формулы без посчитанных значений: откройте файл в Excel "
                                 "и сохраните)." % (line, ", ".join("«%s»" % b for b in bad)))
            rows.append(row)
        if not rows:
            raise SplitError("На листе «Данные» нет строк.")
        ex = _sheet(book, EXPENSE_SHEET)
        if ex is None:
            raise SplitError("В файле нет листа «Расходы».")
        expenses, payers, advance = [], [], None
        head_cols: Dict[str, int] = {}
        payer_cols: Dict[int, str] = {}
        given_amount, given_label, holder_label = None, "", ""
        for line, values in enumerate(ex.iter_rows(values_only=True), start=1):
            values = list(values or [])
            at = head_cols.get("article", 0)
            first = _txt(values[at]) if at < len(values) else ""
            if not head_cols:
                names = [_norm(v) for v in values]
                if "статья" in names and any(n.startswith("сумма") for n in names):
                    head_cols = {"article": names.index("статья"), "amount": next(i for i, n in enumerate(names) if n.startswith("сумма"))}
                    for i, v in enumerate(values):
                        n = _norm(v)
                        if n == "чей расход":
                            head_cols["whose"] = i
                        elif n == "комментарий":
                            head_cols["comment"] = i
                        elif PAYER.match(_txt(v)):
                            payer_cols[i] = PAYER.match(_txt(v)).group(1)
                    payers = list(payer_cols.values())
                continue
            if not first:
                continue
            low = _norm(first)
            if not head_cols.get("done") and low.startswith("итого"):
                head_cols["done"] = 1
                continue
            if head_cols.get("done"):
                amount = _num(values[at + 1]) if at + 1 < len(values) else None
                if " дал" in " " + low and amount:
                    given_amount, given_label = amount, first
                elif low.startswith("осталось у"):
                    holder_label = first
                continue
            amount = _num(values[head_cols["amount"]]) if head_cols["amount"] < len(values) else None
            if amount is None:
                raise SplitError("Лист «Расходы», строка %d: нет суммы (формула без значения: сохраните файл в Excel)." % line)
            if amount <= 0:
                if amount < 0:
                    warnings.append("«%s»: сумма %s меньше 0 — не загружена (возврат внесите вручную корректировкой)." % (first, "−" + _money(-amount)))
                continue
            by_payer = {}
            for i, name in payer_cols.items():
                n = _num(values[i]) if i < len(values) else None
                if n:
                    by_payer[name] = round(n, 2)
            expenses.append({"line": line, "article": _txt(first, finance.MAX_ARTICLE), "amount": round(amount, 2),
                             "whose": _txt(values[head_cols["whose"]]) if "whose" in head_cols and head_cols["whose"] < len(values) else "",
                             "comment": _txt(values[head_cols["comment"]], finance.MAX_COMMENT) if "comment" in head_cols and head_cols["comment"] < len(values) else "",
                             "payers": by_payer})
            if sum(by_payer.values()) - amount >= CENT:
                raise SplitError("Лист «Расходы», строка %d («%s»): оплаты участников %s больше суммы %s." % (
                    line, first, _money(sum(by_payer.values())), _money(amount)))
            if abs(sum(by_payer.values()) - amount) >= CENT and by_payer:
                warnings.append("«%s»: оплаты участников %s ≠ сумме %s — остаток %s без плательщика (из оборота)." % (
                    first, _money(sum(by_payer.values())), _money(amount), _money(amount - sum(by_payer.values()))))
        if not head_cols:
            raise SplitError("Лист «Расходы»: не найдена строка заголовков («Статья», «Сумма»).")
        if given_amount:
            advance = {"amount": round(given_amount, 2), "label": given_label, "holder_label": holder_label}
        hand: Dict[str, float] = {}
        sp = _sheet(book, SPLIT_SHEET)
        if sp is not None:
            col = None
            for values in sp.iter_rows(values_only=True):
                values = list(values or [])
                names = [_norm(v) for v in values]
                if col is None:
                    col = next((i for i, n in enumerate(names) if n.startswith("на руках")), None)
                    continue
                first = _txt(values[0]) if values else ""
                if not first or _norm(first).startswith("итого"):
                    if first:
                        break
                    continue
                n = _num(values[col]) if col < len(values) else None
                if n is not None:
                    hand[first] = round(n, 2)
        days = sorted(r["day"] for r in rows)
        return {"rows": rows, "expenses": expenses, "payers": payers, "advance": advance, "hand": hand,
                "accounts": sorted({r["account"] for r in rows}), "start": days[0], "end": days[-1], "warnings": warnings}
    finally:
        book.close()


def clean_parsed(raw) -> dict:
    """What read_checked gave, back from the form (never trusted): the types and the sizes checked again; SplitError otherwise."""
    bad = SplitError("Данные файла повреждены: загрузите файл заново.")
    if not isinstance(raw, dict) or not isinstance(raw.get("rows"), list) or not isinstance(raw.get("expenses"), list):
        raise bad
    if not raw["rows"] or len(raw["rows"]) > MAX_IMPORT_ROWS or len(raw["expenses"]) > 500:
        raise bad

    def count(v):
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not 0 <= v <= 10000:
            raise bad
        return int(v)

    def amount(v):
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) >= 1e9:
            raise bad
        return float(v)
    rows = []
    for r in raw["rows"]:
        if not isinstance(r, dict):
            raise bad
        try:
            day = check_day(r.get("day"))
        except FinanceError:
            raise bad
        row = {"line": count(r.get("line")) or 0, "day": day, "account": _txt(r.get("account"), MAX_NAME)}
        if not row["account"]:
            raise bad
        for k in ("brand", "size", "model", "point", "code", "result"):
            row[k] = _txt(r.get(k), 80)
        for k in ("qty", "sold_qty", "pay_qty"):
            row[k] = count(r.get(k))
        for k in ("sum_mim", "sum_sale", "profit"):
            row[k] = amount(r.get(k))
        rows.append(row)
    expenses = []
    for e in raw["expenses"]:
        if not isinstance(e, dict) or not isinstance(e.get("payers") or {}, dict):
            raise bad
        try:
            expense = {"line": count(e.get("line")) or 0, "article": finance.check_article(e.get("article")), "amount": check_amount(e.get("amount")),
                       "whose": _txt(e.get("whose"), MAX_NAME), "comment": check_comment(_txt(e.get("comment"), finance.MAX_COMMENT)),
                       "payers": {_txt(k, MAX_NAME): check_amount(v) for k, v in (e.get("payers") or {}).items()}}
        except FinanceError:
            raise bad
        expenses.append(expense)
    payers = [_txt(p, MAX_NAME) for p in raw.get("payers") or [] if isinstance(p, str)][:20]
    hand = {}
    for k, v in (raw.get("hand") or {}).items() if isinstance(raw.get("hand"), dict) else []:
        hand[_txt(k, MAX_NAME)] = amount(v) or 0.0
    adv = raw.get("advance")
    if adv is not None:
        if not isinstance(adv, dict):
            raise bad
        adv = {"amount": amount(adv.get("amount")) or 0.0, "label": _txt(adv.get("label")), "holder_label": _txt(adv.get("holder_label"))}
    days = sorted(r["day"] for r in rows)
    return {"rows": rows, "expenses": expenses, "payers": payers, "advance": adv, "hand": hand, "accounts": sorted({r["account"] for r in rows}),
            "start": days[0], "end": days[-1], "warnings": [_txt(w, 300) for w in raw.get("warnings") or [] if isinstance(w, str)][:20]}


def _named(words: List[str], name: str) -> bool:
    """The name is a phrase of the words; its last word may stand in another case («Зама» in «у Замы»)."""
    parts = name.split()
    if not parts:
        return False
    last = parts[-1]
    stem = last[:-1] if len(last) > 3 else last
    for i in range(len(words) - len(parts) + 1):
        if words[i:i + len(parts) - 1] != parts[:-1]:
            continue
        word = words[i + len(parts) - 1]
        if word == last or (len(stem) >= 3 and word.startswith(stem) and len(word) - len(stem) <= 2):
            return True
    return False


def guess_member(data: dict, text: str) -> Optional[int]:
    """A participant named in the text; None: none or two."""
    words = [w for w in re.split(r"[^\w]+", _norm(text)) if w]
    found = {m["id"] for m in data["members"] if _named(words, " ".join(w for w in re.split(r"[^\w]+", _norm(m["name"])) if w))}
    return found.pop() if len(found) == 1 else None


def guess_account(data: dict, label: str) -> str:
    """The account of the settings for a label of the file: by its label or alias, else by the stem of a word («Аккаунт Паши»)."""
    mapped = account_of(data, label)
    if mapped in {a["label"] for a in data["accounts"]}:
        return mapped
    key = _norm(label)
    for a in data["accounts"]:
        for name in [a["label"]] + a["aliases"]:
            n = _norm(name)
            stem = n[:-1] if len(n) > 3 else n
            if key.startswith(stem) or stem.startswith(key[:-1] if len(key) > 3 else key):
                return a["label"]
    return ""


def import_plan(conn, parsed: dict) -> dict:
    """What the form shows before the import: the mapping guessed (the person checks it) and the period."""
    data = settings(conn)
    whose = sorted({e["whose"] for e in parsed["expenses"] if e["whose"]})
    special = {"общий": SPLIT_COMMON, "общие": SPLIT_COMMON, "точки": SPLIT_POINTS}
    return {"accounts": {label: guess_account(data, label) for label in parsed["accounts"]},
            "whose": {w: special.get(_norm(w)) or (SPLIT_ACCOUNT + guess_account(data, w) if guess_account(data, w) else "") for w in whose},
            "payers": {p: guess_member(data, p) for p in parsed["payers"]},
            "hand": {name: {"amount": amount, "member": guess_member(data, name)} for name, amount in parsed["hand"].items()},
            "advance": dict(parsed["advance"], giver=guess_member(data, parsed["advance"]["label"].split("(")[0]),
                            holder=guess_member(data, parsed["advance"]["holder_label"])) if parsed["advance"] else None}


def _overlap(conn, start: str, end: str) -> None:
    for b in imports(conn):
        if b["start"] <= end and b["end"] >= start:
            raise SplitError("Уже есть импорт проверенного периода %s–%s: сначала отмените его." % (_ru_day(b["start"]), _ru_day(b["end"])))
    for p in periods(conn):
        if p["start"] <= end and p["end"] >= start:
            raise SplitError("Период %s–%s закрыт: в него нельзя импортировать." % (_ru_day(p["start"]), _ru_day(p["end"])))


def apply_import(conn, parsed: dict, mapping: dict, start, end, now: str, author: str, verified: str = "") -> int:
    """_apply_import under the write lock: of two presses at the same moment the second sees the import of the first (_overlap). Not
    committed: the caller commits."""
    begun = not conn.in_transaction
    if begun:
        conn.execute("BEGIN IMMEDIATE")
    try:
        return _apply_import(conn, parsed, mapping, start, end, now, author, verified)
    except Exception:
        if begun:
            conn.rollback()
        raise


def _apply_import(conn, parsed: dict, mapping: dict, start, end, now: str, author: str, verified: str = "") -> int:
    """Writes the checked period: its rows (finance_verified_row), its expenses into «Расходы» (one row a payer, the day = the period's
    end), «Выдано на расходы», «на руках» by participant, and the report «было → станет» against the panel. Nothing of the panel is
    changed or deleted; nothing goes to the orders nor to the Google table.
    mapping: {"accounts": {file label: account label}, "whose": {file text: split_to}, "payers": {file name: member id},
              "hand": {member id: amount}, "advance": {"giver", "holder", "amount"} | None}."""
    start, end = check_period(start, end)
    data = settings(conn)
    labels = {a["label"] for a in data["accounts"]}
    members = member_names(conn, data)
    days = sorted(r["day"] for r in parsed["rows"])
    if not days or start > days[0] or end < days[-1]:
        raise SplitError("Период импорта должен включать все строки файла (%s–%s): расходы и «на руках» файла — за весь файл."
                         % (_ru_day(days[0]), _ru_day(days[-1])) if days else "В файле нет строк.")
    rows = parsed["rows"]
    for label in sorted({r["account"] for r in rows}):
        if mapping["accounts"].get(label) not in labels:
            raise SplitError("Аккаунт «%s» из файла: выберите аккаунт из настроек раздела." % label)
    for e in parsed["expenses"]:
        if sum(e["payers"].values()) - e["amount"] >= CENT:
            raise SplitError("«%s»: оплаты участников больше суммы расхода." % e["article"])
        if e["whose"] and e["whose"] not in mapping["whose"]:
            raise SplitError("«Чей расход» «%s»: выберите, куда он относится." % e["whose"])
        for payer in e["payers"]:
            if mapping["payers"].get(payer) not in members:
                raise SplitError("«Платил %s»: выберите участника." % payer)
    for member_id in mapping["hand"]:
        if member_id not in members:
            raise SplitError("«На руках»: выберите участника.")
    _overlap(conn, start, end)
    verified = verified or "проверено администратором %s" % _ru_day(now[:10])[:5]
    report = import_report(conn, rows, parsed, mapping, start, end)
    if start < days[0] or end > days[-1]:
        report["notes"].append("Период импорта шире строк файла (%s–%s): продажи панели за дни без строк файла в раздел не берутся." % (
            _ru_day(days[0]), _ru_day(days[-1])))
    report["notes"] += parsed.get("warnings", [])
    cur = conn.execute("INSERT INTO finance_import (title, start_day, end_day, verified, hand_json, report_json, author, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       ("Проверенный период %s–%s" % (_ru_day(start), _ru_day(end)), start, end, verified,
                        json.dumps({str(k): v for k, v in mapping["hand"].items()}), json.dumps(report, ensure_ascii=False), author, now))
    batch = int(cur.lastrowid)
    conn.executemany("INSERT INTO finance_verified_row (batch_id, line, day, account, brand, size, model, qty, sum_mim, sum_sale, profit, point, "
                     "code, result, sold_qty, pay_qty) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     [(batch, r["line"], r["day"], mapping["accounts"][r["account"]], r["brand"], r["size"], r["model"], r["qty"] or 0,
                       r["sum_mim"] or 0, r["sum_sale"] or 0, r["profit"] or 0, r["point"], r["code"], r["result"], r["sold_qty"] or 0,
                       r["pay_qty"] or 0) for r in rows])
    for e in parsed["expenses"]:
        split_to = mapping["whose"].get(e["whose"], "") if e["whose"] else ""
        note = ("из файла: " + e["comment"]) if e["comment"] else "из файла"
        parts = [(mapping["payers"][p], amount) for p, amount in e["payers"].items()]
        rest = round(e["amount"] - sum(a for _, a in parts), 2)
        if rest >= CENT:
            parts.append((None, rest))
        for payer, amount in parts:
            if amount < CENT:
                continue
            finance.add_expense(conn, end, e["article"], amount, note[:finance.MAX_COMMENT], now, author, split_to=split_to,
                                payer=str(payer) if payer else "", batch_id=batch)
    adv = mapping.get("advance")
    if adv and adv.get("amount"):
        add_advance(conn, end, adv["giver"], adv["holder"], adv["amount"], "из файла", now, author, batch_id=batch)
    _event(conn, now, author, "import", batch, "add", "Импорт проверенного периода %s–%s (%s): строк %d, расходов %d" % (
        _ru_day(start), _ru_day(end), verified, len(rows), len(parsed["expenses"])))
    return batch


def import_report(conn, rows: List[dict], parsed: dict, mapping: dict, start: str, end: str) -> dict:
    """«Было → станет» of the period: what the panel counts and what the file says. Nothing is changed by it."""
    data = settings(conn)
    panel = panel_data(conn, start, end, lambda day: False)
    file_acc: Dict[str, dict] = {}
    file_points: Dict[str, int] = {}
    for r in rows:
        label = mapping["accounts"][r["account"]]
        got = file_acc.setdefault(label, {"sold": 0, "pay": 0, "profit": 0.0})
        got["sold"] += r["sold_qty"] or 0
        got["pay"] += r["pay_qty"] or 0
        if r["result"] == SOLD_RESULT:
            got["profit"] += r["profit"] or 0
        file_points[r["point"] or "точка не указана"] = file_points.get(r["point"] or "точка не указана", 0) + (r["pay_qty"] or 0)
    accounts = []
    panel_acc = {}
    for label, got in panel["accounts"].items():
        mine = panel_acc.setdefault(account_of(data, label), {"sold": 0, "pay": 0, "profit": 0.0})
        for k in mine:
            mine[k] += got[k]
    for label in sorted(set(file_acc) | set(panel_acc)):
        was, will = panel_acc.get(label, {"sold": 0, "pay": 0, "profit": 0.0}), file_acc.get(label, {"sold": 0, "pay": 0, "profit": 0.0})
        accounts.append({"label": label, "sold": [was["sold"], will["sold"]], "pay": [was["pay"], will["pay"]],
                         "profit": [round(was["profit"], 2), round(will["profit"], 2)]})
    points = [{"point": p, "pay": [panel["points"].get(p, 0), file_points.get(p, 0)]} for p in sorted(set(panel["points"]) | set(file_points))]
    kept = [{"day": e["day"], "article": e["article"], "amount": e["amount"]} for e in finance.list_expenses(conn, start, end) if not e["batch_id"]]
    names = member_names(conn, data)
    receipts = _receipts_by_login(conn, start, end, lambda day: False)
    hand = []
    for m in data["members"]:
        was = round(sum(receipts.get(login, 0.0) for login in m["logins"]), 2)
        will = round(float(mapping["hand"].get(m["id"], 0.0)), 2)
        if was or will:
            hand.append({"name": names[m["id"]], "hand": [was, will]})
    return {"accounts": accounts, "points": points, "kept_expenses": kept, "hand": hand, "notes": []}


@finance.locked
def cancel_import(conn, batch_id: int, now: str, author: str) -> None:
    """Soft: the import, its expenses and «Выдано на расходы» get deleted_at; its rows stay (read by an active import only)."""
    b = get_import(conn, batch_id)
    for p in periods(conn):
        if p["start"] <= b["end"] and p["end"] >= b["start"]:
            raise SplitError("Импорт входит в закрытый период %s–%s: отменить нельзя." % (_ru_day(p["start"]), _ru_day(p["end"])))
    conn.execute("UPDATE finance_import SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, batch_id))
    n = conn.execute("UPDATE finance_expense SET deleted_at = ?, deleted_by = ? WHERE batch_id = ? AND deleted_at = ''", (now, author, batch_id)).rowcount
    conn.execute("UPDATE finance_advance SET deleted_at = ?, deleted_by = ? WHERE batch_id = ? AND deleted_at = ''", (now, author, batch_id))
    _event(conn, now, author, "import", batch_id, "delete", "Импорт %s–%s отменён: его расходы (%d) помечены удалёнными, видны в журнале" % (
        _ru_day(b["start"]), _ru_day(b["end"]), n))
