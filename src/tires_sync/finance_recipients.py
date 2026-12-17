"""«Финансы → Получено на карту → Получатели денег» (the owner 2026-12-12): who may be named as the one who got the money.

The list is made of what the panel knows, the owner's own changes on top (table money_recipient, one row a key):
- the people of the panel (the administrators, the partners, the operators, the managers of the points — every role but the client) by
  their login, and the main login of the shared password (the panel's AUTHOR) when no panel user has it;
- each point no active manager of the panel answers for — a B2B partner «Пункт выдачи» among them (b2b_point) — as «point:<id>»;
- the receivers the owner added by hand («r:<n>»: a card of somebody else, a cash box…);
- a login a row of «Получено на карту» names and nobody has any more (kept, hidden: its money never vanishes).

Changes: a name of its own (the list shows it, the person's name elsewhere stays), hidden (out of the choice, its rows stay), deleted (an own
receiver without rows; one with rows is hidden), merged into another receiver (its rows count as that one's: the totals, the wallet),
the wallet of ДДС.

The same name twice (2026-12-12: one name twice in the list) is a person under two logins: the main login of the shared password shown by its name
(users.main_name) and the person's own panel user, or a switched-off old login of his. When exactly one active panel user has the name,
the others of it are merged into him by themselves (`auto`); «Разъединить» keeps them apart for good (keep_apart). Two active users of
one name are both kept, the login added to the name.

The wallet. A receiver of a participant of «Раздел прибыли» is the participant's logins (split_member.logins: one place for «На руках» and
ДДС, as before); «Общая касса» or «Наличные у точек» is kept here; «не привязан» — the money is «Не указан» in ДДС, as before. A merged
receiver without a wallet of its own takes its target's (wallet_for); its own binding, if any, stays first — nothing that was counted moves.

The wallet by the kind (the owner 2026-12-14: «кошелёк получателя не должен быть "Не указан"»): a receiver bound by nobody takes the
wallet its kind says — a point (its manager's login or «point:<id>») and a B2B partner «Пункт выдачи» → the cash wallet of the points as
ДДС counts the clients' cash (finance_dds «Клиент заплатил на точке — в кошелёк», «Наличные у точек» by default; b2b_cash: the partner's
cash lies there too). A person not in «Раздел прибыли», an own receiver, a deleted login: no kind wallet — «Не указан», «Выберите кошелёк».
A binding by hand stays first. Nothing is written: the rows of before are counted by the rule when read; a day of a closed period
(finance.closed_period) is counted as before (no kind wallet) — finance_ledger.entries."""
from __future__ import annotations

import json
from typing import Callable, Dict, List, Optional

from . import users
from .finance import FinanceError, _event

POINT, OWN = "point:", "r:"
MAX_NAME = 60
AUTO_KINDS = ("point", "b2b")                      # the kinds whose money lies in the cash of the points by themselves
KINDS = {"user": "сотрудник", "point": "точка", "b2b": "B2B-партнёр", "custom": "добавлен вручную", "gone": "удалённый пользователь"}
ROLE_WORDS = {"owner": "администратор", "partner": "партнёр", "chats": "оператор", "viewer": "наблюдатель", "point": "точка", "driver": "водитель"}


class RecipientError(FinanceError):
    """A refused change; the text is for the person."""


def _norm(text) -> str:
    return " ".join(str(text or "").replace("ё", "е").replace("Ё", "Е").lower().split())


def _rows(conn) -> Dict[str, dict]:
    out = {}
    for r in conn.execute("SELECT key, name, wallet, hidden, merged_into, custom, keep_apart, position FROM money_recipient"):
        out[r[0]] = {"key": r[0], "name": r[1], "wallet": r[2], "hidden": bool(r[3]), "merged_into": r[4], "custom": bool(r[5]),
                     "keep_apart": bool(r[6]), "position": r[7]}
    return out


def _base(conn, main_login: str) -> List[dict]:
    """What the panel knows, before the owner's changes: [{key, label, kind, active, user (an active panel user), note}]."""
    out, seen = [], set()
    people = [u for u in users.list_users(conn) if u["role"] != "client"]
    points = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    if main_login and not users.exists(conn, main_login):
        out.append({"key": main_login, "label": users.person_name(conn, main_login, main_login), "kind": "user", "active": True,
                    "user": False, "note": "общий вход по паролю панели"})
        seen.add(main_login)
    managed = set()
    for u in people:
        label = u["display_name"] or u["login"]
        note = ROLE_WORDS.get(u["role"], "сотрудник")
        if u["role"] == "point" and u["point_id"] in points:
            note = "точка «%s»" % points[u["point_id"]]
            if u["active"]:
                managed.add(u["point_id"])
        if not u["active"]:
            note += ", выключен"
        out.append({"key": u["login"], "label": label, "kind": "point" if u["role"] == "point" else "user", "active": u["active"],
                    "user": u["active"], "note": note})
        seen.add(u["login"])
    b2b = {r[0] for r in conn.execute("SELECT point_id FROM b2b_point")}
    for pid, name in sorted(points.items(), key=lambda kv: kv[1]):
        if pid in managed:
            continue
        key = POINT + str(pid)
        out.append({"key": key, "label": name, "kind": "b2b" if pid in b2b else "point", "active": True, "user": False,
                    "note": "B2B-партнёр, пункт выдачи" if pid in b2b else "точка без своего входа"})
        seen.add(key)
    for (key,) in conn.execute("SELECT DISTINCT receiver FROM finance_card_receipt WHERE receiver != ''"):
        if key not in seen and not key.startswith(OWN):
            out.append({"key": key, "label": users.person_name(conn, key, main_login), "kind": "gone", "active": False, "user": False,
                        "note": "такого пользователя больше нет"})
            seen.add(key)
    return out


def listing(conn, main_login: str) -> List[dict]:
    """Every receiver with the owner's changes: [{key, label, base, kind, kind_word, note, hidden, merged_into, auto, keep_apart, custom,
    wallet (where its own money goes: a key of finance_ledger or ""), own_wallet}]. `merged_into` is the receiver it ends in."""
    saved = _rows(conn)
    items = []
    for b in _base(conn, main_login):
        row = saved.get(b["key"], {})
        items.append(dict(b, base=b["label"], label=row.get("name") or b["label"], hidden=bool(row.get("hidden")) or not b["active"],
                          merged_into=row.get("merged_into") or "", keep_apart=bool(row.get("keep_apart")), custom=False, auto=False,
                          position=row.get("position", 0), own_wallet=row.get("wallet") or ""))
    for key, row in saved.items():
        if row["custom"]:
            items.append({"key": key, "label": row["name"] or key, "base": row["name"] or key, "kind": "custom", "active": True, "user": False,
                          "note": "", "hidden": row["hidden"], "merged_into": row["merged_into"], "keep_apart": row["keep_apart"],
                          "custom": True, "auto": False, "position": row["position"], "own_wallet": row["wallet"] or ""})
    by_key = {i["key"]: i for i in items}
    for i in items:                                     # a merge into a receiver no longer here is no merge
        if i["merged_into"] and (i["merged_into"] not in by_key or i["merged_into"] == i["key"]):
            i["merged_into"] = ""
    groups: Dict[str, List[dict]] = {}
    for i in items:
        groups.setdefault(_norm(i["label"]), []).append(i)
    for same in groups.values():
        if len(same) < 2:
            continue
        live = [i for i in same if i["user"] and not i["merged_into"]]
        if len(live) == 1:
            for i in same:
                if i is not live[0] and not i["user"] and not i["merged_into"] and not i["keep_apart"] and not i["custom"]:
                    i["merged_into"], i["auto"] = live[0]["key"], True
        elif len(live) > 1:
            for i in live:
                i["label"] = "%s (%s)" % (i["label"], i["key"])
    for i in items:                                     # a chain of merges ends in one receiver (a loop: no merge)
        target, seen = i["merged_into"], {i["key"]}
        while target and by_key[target]["merged_into"] and target not in seen:
            seen.add(target)
            target = by_key[target]["merged_into"]
        i["merged_into"] = "" if target in seen else target
    cash = cash_wallet(conn)
    for i in items:
        i["kind_word"] = KINDS[i["kind"]]
        i["auto_wallet"] = cash if i["kind"] in AUTO_KINDS else ""
    return sorted(items, key=lambda i: (i["merged_into"] != "", i["kind"] in ("gone",), i["position"], _norm(i["label"])))


def choices(conn, main_login: str, keep: str = "") -> List[dict]:
    """The receivers to choose from (not hidden, not merged), as {"login": key, "label"}; `keep`: a key already chosen stays offered."""
    out = [{"login": i["key"], "label": i["label"]} for i in listing(conn, main_login) if not i["hidden"] and not i["merged_into"]]
    if keep and keep not in {o["login"] for o in out}:
        out.append({"login": keep, "label": label_fn(conn, main_login)(keep)})
    return out


def every(conn, main_login: str) -> List[dict]:
    """All the receivers, hidden and merged too (the logins of the participants of «Раздел прибыли» must keep every one)."""
    return [{"login": i["key"], "label": i["label"] + (" (скрыт)" if i["hidden"] else "")} for i in listing(conn, main_login)]


def label_fn(conn, main_login: str) -> Callable[[str], str]:
    """How a receiver is shown in «Финансы»: its name in the list (a merged one — the name of the receiver it ends in); a login the list
    lacks — the person's name, else the login."""
    items = {i["key"]: i for i in listing(conn, main_login)}

    def name(key: str) -> str:
        i = items.get(key)
        if i is None:
            return users.person_name(conn, key, main_login)
        return items[i["merged_into"]]["label"] if i["merged_into"] else i["label"]
    return name


def resolve_map(conn, main_login: str) -> Dict[str, str]:
    """Key → the receiver its rows count as (itself when not merged)."""
    return {i["key"]: (i["merged_into"] or i["key"]) for i in listing(conn, main_login)}


def group_keys(conn, main_login: str, key: str) -> List[str]:
    """The keys whose rows count as `key`'s (the filter «Кто получил»)."""
    found = [k for k, t in resolve_map(conn, main_login).items() if t == key]
    return found or [key]


def cash_wallet(conn) -> str:
    """The wallet of the clients' cash at the points as ДДС counts it (finance_dds settings), "" when that is «Не указан»."""
    from . import finance_dds, finance_ledger as fl
    wallet = finance_dds.settings(conn)["cash_wallet"]
    return "" if wallet in ("", fl.NONE) else wallet


# The wallet by the kind came on 2026-12-14 (#284). A period closed before that was closed with the receipts of points in «Не указан»: it
# stays so. A period closed later was closed with them in the cash of the points: the close never moves them (the review 2026-12-15).
AUTO_CLOSED_BEFORE = "2026-12-14T18:00:00"


def closed_before_auto(conn, day: str) -> bool:
    """The day lies in a period closed before the wallet by the kind existed (its receipts of the points stay «Не указан»)."""
    return conn.execute("SELECT 1 FROM finance_period WHERE start_day <= ? AND end_day >= ? AND closed_at < ? LIMIT 1",
                        (day, day, AUTO_CLOSED_BEFORE)).fetchone() is not None


def own_wallets(conn) -> Dict[str, str]:
    return {k: r["wallet"] for k, r in _rows(conn).items() if r["wallet"]}


def wallet_for(key: str, login_owner: Dict[str, int], kept: Dict[str, str], resolved: Dict[str, str],
               auto: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Where the money of a receiver lies: "m:<id>" (a participant's own), a wallet kept here, the wallet of its kind (`auto`), or None
    (not known: «Не указан»). A binding by hand first — its own, then its target's (a merged receiver); then the kind of the receiver
    its rows count as, then its own kind."""
    from . import finance_ledger as fl
    keys = tuple(dict.fromkeys((key, resolved.get(key, key))))
    for k in keys:
        if k in login_owner:
            return fl.OWN + str(login_owner[k])
        if kept.get(k):
            return kept[k]
    for k in reversed(keys):
        if auto and auto.get(k):
            return auto[k]
    return None


def member_of(key: str, login_owner: Dict[str, int], kept: Dict[str, str], resolved: Dict[str, str], auto: Optional[Dict[str, str]] = None):
    """For «На руках» of «Раздел прибыли»: the participant whose hands the money is on; "elsewhere" — the receiver's money is in a wallet
    that is nobody's («Общая касса», «Наличные у точек»); None — not bound."""
    wallet = wallet_for(key, login_owner, kept, resolved, auto)
    if wallet is None:
        return None
    if wallet.startswith("m:"):
        return int(wallet[2:])
    return "elsewhere"


def context(conn, main_login: str = "owner") -> dict:
    """What ledger and split need to place a receiver's money: {"kept", "resolved", "auto" (key → the wallet of its kind)}."""
    items = listing(conn, main_login)
    return {"kept": own_wallets(conn), "resolved": {i["key"]: (i["merged_into"] or i["key"]) for i in items},
            "auto": {i["key"]: i["auto_wallet"] for i in items if i["auto_wallet"]}}


# ---- the owner's changes ------------------------------------------------------------------------------------------------------------------

def _name(value) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > MAX_NAME:
        raise RecipientError("Имя получателя: не длиннее %d знаков." % MAX_NAME)
    return text


def _upsert(conn, key: str, now: str, author: str, **values) -> None:
    conn.execute("INSERT INTO money_recipient (key, created_at, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO NOTHING",
                 (key, now, now, author))
    sets = ", ".join("%s = ?" % k for k in values)
    conn.execute("UPDATE money_recipient SET %s, updated_at = ?, updated_by = ? WHERE key = ?" % sets, tuple(values.values()) + (now, author, key))


def wallet_choices(conn) -> List[dict]:
    """The wallets a receiver is bound to: a participant's own money, «Общая касса», «Наличные у точек», or none."""
    from . import finance_ledger as fl
    keep = (fl.COMMON, fl.POINTS)
    return [{"key": "", "name": AUTO_NAME}] + [
        w for w in fl.wallets(conn) if w["key"].startswith(fl.OWN) or w["key"] in keep]


AUTO_NAME = "Сам по типу получателя"


def effective(conn, main_login: str) -> Dict[str, dict]:
    """For «Получатели денег»: key → {"wallet" (where its money goes now, "" — «Не указан»), "how": "hand" (bound by hand, its own or its
    target's) / "kind" (by its kind) / "none"}."""
    from . import finance_split
    items = listing(conn, main_login)
    login_owner: Dict[str, int] = {}
    for m in finance_split.settings(conn)["members"]:                   # as finance_ledger.entries and the split count it
        for login in m["logins"]:
            login_owner.setdefault(login, m["id"])
    kept = own_wallets(conn)
    resolved = {i["key"]: (i["merged_into"] or i["key"]) for i in items}
    auto = {i["key"]: i["auto_wallet"] for i in items if i["auto_wallet"]}
    out = {}
    for i in items:
        hand = wallet_for(i["key"], login_owner, kept, resolved)
        if hand:
            out[i["key"]] = {"wallet": hand, "how": "hand"}
            continue
        wallet = wallet_for(i["key"], login_owner, kept, resolved, auto)
        out[i["key"]] = {"wallet": wallet or "", "how": "kind" if wallet else "none"}
    return out


def _members(conn) -> List[tuple]:
    return [(r[0], r[1], json.loads(r[2] or "[]")) for r in conn.execute("SELECT id, name, logins FROM split_member ORDER BY position, id")]


def bound_wallet(conn, key: str) -> str:
    """The wallet chosen for the receiver itself (not through a merge): "m:<id>", a kept one, or ""."""
    from . import finance_ledger as fl
    for mid, _name_, logins in _members(conn):
        if key in logins:
            return fl.OWN + str(mid)
    return _rows(conn).get(key, {}).get("wallet", "") or ""


def _set_wallet(conn, key: str, wallet: str, now: str, author: str) -> Optional[str]:
    """Binds the receiver: a participant → its key in his logins (out of any other's), the wallet kept here empty; «Общая касса» /
    «Наличные у точек» → kept here, out of every participant's logins; "" → neither. Returns the text of the change or None."""
    from . import finance_ledger as fl
    was = bound_wallet(conn, key)
    if wallet == was:
        return None
    allowed = {w["key"] for w in wallet_choices(conn)}
    if wallet not in allowed:
        raise RecipientError("Кошелёк: выберите из списка.")
    target = fl.member_of(wallet) if wallet.startswith(fl.OWN) else None
    for mid, _n, logins in _members(conn):
        want = sorted(set(logins) - {key} | ({key} if mid == target else set()))
        if want != sorted(logins):
            conn.execute("UPDATE split_member SET logins = ? WHERE id = ?", (json.dumps(want, ensure_ascii=False), mid))
    _upsert(conn, key, now, author, wallet="" if target is not None else wallet)
    label = lambda k: dict((w["key"], w["name"]) for w in wallet_choices(conn)).get(k, k)     # noqa: E731
    return "кошелёк «%s» → «%s»" % (label(was), label(wallet))


def save(conn, rows: List[dict], main_login: str, now: str, author: str) -> int:
    """«Сохранить всё»: rows [{key, name, wallet, hidden, merged_into}] of the receivers shown. Returns how many were changed; the journal
    names each change. A name equal to the list's own is stored as none (it follows the person)."""
    items = {i["key"]: i for i in listing(conn, main_login)}
    saved = _rows(conn)
    changed = 0
    for r in rows:
        key = str(r.get("key") or "")
        if key not in items:
            continue
        item, old = items[key], saved.get(key, {})
        texts = []
        name = _name(r.get("name"))
        own = "" if not name or name == item["base"] else name
        if own != (old.get("name") or ""):
            _upsert(conn, key, now, author, name=own)
            texts.append("имя «%s» → «%s»" % (old.get("name") or item["base"], own or item["base"]))
        hidden = bool(r.get("hidden"))
        if hidden != bool(old.get("hidden")) and item["active"]:            # a switched-off user is hidden anyway
            _upsert(conn, key, now, author, hidden=int(hidden))
            texts.append("скрыт" if hidden else "снова в списке")
        merge = str(r.get("merged_into") or "")
        if merge != item["merged_into"]:
            texts += _merge(conn, items, key, merge, now, author)
        if "wallet" in r:
            text = _set_wallet(conn, key, str(r.get("wallet") or ""), now, author)
            if text:
                texts.append(text)
        if texts:
            changed += 1
            _event(conn, now, author, "recipient", 0, "edit", "Получатель «%s»: %s" % (item["label"], "; ".join(texts)))
    return changed


def _merge(conn, items: Dict[str, dict], key: str, into: str, now: str, author: str) -> List[str]:
    item = items[key]
    if into:
        if into not in items or into == key:
            raise RecipientError("Объединить: выберите другого получателя из списка.")
        target = items[into]["merged_into"] or into
        if target == key:
            raise RecipientError("Нельзя объединить получателя с тем, кто сам объединён с ним.")
        _upsert(conn, key, now, author, merged_into=target, keep_apart=0)
        return ["объединён с «%s» — его записи считаются записями «%s»" % (items[target]["label"], items[target]["label"])]
    _upsert(conn, key, now, author, merged_into="", keep_apart=1)
    return ["разъединён"]


def add(conn, name, wallet, now: str, author: str) -> str:
    """«+ Добавить получателя»: a receiver of the owner's own (a card of somebody not in the panel, a cash box)."""
    name = _name(name)
    if not name:
        raise RecipientError("Впишите имя получателя.")
    known = {_norm(n) for (n,) in conn.execute("SELECT name FROM money_recipient WHERE custom = 1")}
    if _norm(name) in known:
        raise RecipientError("Получатель «%s» уже есть." % name)
    row = conn.execute("SELECT COALESCE(MAX(CAST(substr(key, 3) AS INTEGER)), 0) FROM money_recipient WHERE key LIKE 'r:%'").fetchone()
    key = OWN + str(int(row[0] or 0) + 1)
    _upsert(conn, key, now, author, name=name, custom=1)
    text = _set_wallet(conn, key, str(wallet or ""), now, author)
    _event(conn, now, author, "recipient", 0, "add", "Добавлен получатель «%s»%s" % (name, ("; " + text) if text else ""))
    return key


def remove(conn, key: str, now: str, author: str) -> str:
    """«Удалить»: an own receiver without rows goes; any other (or one with rows) is hidden — its rows stay as they are. Returns "deleted"
    or "hidden"."""
    row = _rows(conn).get(key)
    used = conn.execute("SELECT 1 FROM finance_card_receipt WHERE receiver = ? LIMIT 1", (key,)).fetchone() is not None
    name = (row or {}).get("name") or key
    if row and row["custom"] and not used:
        _set_wallet(conn, key, "", now, author)
        conn.execute("DELETE FROM money_recipient WHERE key = ?", (key,))
        conn.execute("UPDATE money_recipient SET merged_into = '' WHERE merged_into = ?", (key,))
        _event(conn, now, author, "recipient", 0, "delete", "Получатель «%s» удалён" % name)
        return "deleted"
    _upsert(conn, key, now, author, hidden=1)
    _event(conn, now, author, "recipient", 0, "hide", "Получатель «%s» скрыт: по нему есть записи или он из панели" % name)
    return "hidden"


def counts(conn) -> Dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT receiver, COUNT(*) FROM finance_card_receipt WHERE deleted_at = '' GROUP BY receiver")}
