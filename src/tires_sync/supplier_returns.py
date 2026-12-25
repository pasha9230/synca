"""«Работа с поставщиком → Возвраты» (the owner 2026-12-24): the returns to agree with the supplier (MIM) and to hand over, by point.

What a return to the supplier is — nothing new is counted: the orders the panel already returns (order_oth) — on «Согласование возврата» /
«На возврат» (orders.RETURN_AGREE / RETURN_GIVEN), with the agreement of oth_return_plan (the date the supplier takes the tyres) and the
act signed (the point's «Подписал акт и отдал» or the office's «Вернули поставщику»). The states of this tab follow from those data:
- «Ждёт письма»: on the return, not agreed, no letter about it since it came to its stage;
- «Письмо отправлено»: the same, a letter about it went (a letter «Возврат / согласование возврата» of the order, or the letter of its point);
- «Согласовано»: agreed for a day still ahead; «Ждёт забора»: the day came (today or earlier), the act is not signed;
- «Забрали»: the act signed (shown TAKEN_DAYS days).
Money is not touched here: the refund stays the one of order_oth.sign_act.

The letter of a point (supplier_mail.RETURNS: the agreement and the day of the pickup): a draft is made by the schedule (SCHEDULE_KEY: off /
once a week — by default — on a day and a time / every N days / every day; orders-tick runs hourly) or by «Собрать письмо»; it goes ONLY
when a person presses «Проверить и отправить» (the existing Gmail and journal of letters). Every letter goes to the journal of each of its
orders (the kind «supplier_mail», as the other letters); the agreement and the pickup are written there by order_oth as before. Only the
office (the right «supplier»), never a point."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from . import orders, store

WAIT, MAILED, AGREED, PICKUP, TAKEN = "wait", "mailed", "agreed", "pickup", "taken"
NAMES = {WAIT: "Ждёт письма", MAILED: "Письмо отправлено", AGREED: "Согласовано", PICKUP: "Ждёт забора", TAKEN: "Забрали"}
HINTS = {WAIT: "поставщику ещё не писали", MAILED: "ждём ответа поставщика, затем «Согласовано» с датой",
         AGREED: "поставщик заберёт в согласованный день", PICKUP: "день забора настал, точка ещё не отдала по акту",
         TAKEN: "отдано поставщику по акту"}
LEVELS = {WAIT: "red", MAILED: "amber", AGREED: "", PICKUP: "amber", TAKEN: "ok"}
TAKEN_DAYS = 14
LETTER_KEYS = ("return", "returns")                 # supplier_mail: the letter of one order about its return, the letter of a point
AUTO = "авто"
DRAFT, SENDING, SENT, DROPPED = "draft", "sending", "sent", "dropped"

SCHEDULE_KEY = "supplier_returns_schedule"          # app_state JSON {"mode", "weekday", "time", "days"}
LAST_KEY = "supplier_returns_last"                  # app_state: the moment (ISO) of the last slot the drafts were made for
MODES = {"off": "Выключено", "weekly": "Раз в неделю", "every": "Каждые N дней", "daily": "Каждый день"}
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
DEFAULT = {"mode": "weekly", "weekday": 0, "time": "10:00", "days": 7}
DAYS_MAX = 60
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
ACTION_SCHEDULE = "supplier_returns_schedule"
ACTION_DRAFT = "supplier_returns_draft"


class ReturnsError(ValueError):
    """A refused setting or step; the text is for the person."""


# ---- the returns and their states ------------------------------------------------------------------------------------------------------

def _return_stage_ids(conn) -> List[int]:
    return [r[0] for r in conn.execute("SELECT id FROM order_stage WHERE code IN (?, ?)", (orders.RETURN_AGREE, orders.RETURN_GIVEN))]


def _letters(conn, ids: List[int]) -> Dict[int, List[str]]:
    """order → the moments (ISO) the letters about its return went (sent only), the latest last."""
    out: Dict[int, List[str]] = {}
    for start in range(0, len(ids), 400):
        part = ids[start:start + 400]
        marks = ",".join("?" * len(part))
        keys = ",".join("?" * len(LETTER_KEYS))
        for order_id, at in conn.execute(
                "SELECT order_id, created_at FROM supplier_mail WHERE status = 'sent' AND template IN (%s) AND order_id IN (%s) "
                "UNION ALL SELECT l.order_id, m.created_at FROM supplier_mail_link l JOIN supplier_mail m ON m.id = l.mail_id "
                "WHERE m.status = 'sent' AND m.template IN (%s) AND l.order_id IN (%s) ORDER BY 2" % (keys, marks, keys, marks),
                list(LETTER_KEYS) + part + list(LETTER_KEYS) + part):
            out.setdefault(order_id, []).append(at)
    return out


def _sent_since(letters: List[str], since: str) -> str:
    """The last letter at or after `since` (the order came to its stage); '' — none."""
    later = [at for at in letters if at >= (since or "")]
    return later[-1] if later else ""


def state_of(plan: Optional[dict], letter_at: str, today: str) -> str:
    if plan is not None and plan.get("signed_at"):
        return TAKEN
    if plan is not None:
        return PICKUP if (plan.get("return_date") or "") <= today else AGREED
    return MAILED if letter_at else WAIT


def rows(conn, today: str) -> List[dict]:
    """Every return of the tab: [{"card", "state", "name", "plan", "letter_at", "point_id", "point"}], by point and state."""
    from . import order_oth
    stage_ids = _return_stage_ids(conn)
    since = (date.fromisoformat(today) - timedelta(days=TAKEN_DAYS)).isoformat()
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM order_card WHERE stage_id IN (%s)" % (",".join("?" * len(stage_ids)) or "NULL"), stage_ids)] if stage_ids else []
    ids += [r[0] for r in conn.execute("SELECT p.order_id FROM oth_return_plan p JOIN order_card c ON c.id = p.order_id "
                                       "WHERE p.signed_at IS NOT NULL AND p.signed_at >= ?", (since,)) if r[0] not in ids]
    plans = order_oth.plans(conn)
    letters = _letters(conn, ids)
    out = []
    for card_id in sorted(set(ids)):
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            continue
        plan = plans.get(card_id)
        if plan is None and card["stage"].get("code") not in (orders.RETURN_AGREE, orders.RETURN_GIVEN):
            continue
        letter_at = _sent_since(letters.get(card_id, []), card.get("entered_at") or "")
        state = state_of(plan, letter_at, today)
        point = (card.get("point") or {}).get("name") or ""
        out.append({"card": card, "state": state, "name": NAMES[state], "plan": plan, "letter_at": letter_at,
                    "point_id": card.get("point_id") or 0, "point": point or "Без точки"})
    order = list(NAMES)
    return sorted(out, key=lambda r: (r["point"], order.index(r["state"]), r["card"]["id"]))


def by_point(items: List[dict]) -> List[dict]:
    """[{"point_id", "point", "rows", "counts": {state: n}}] in the order of the names."""
    groups: Dict[int, dict] = {}
    for r in items:
        g = groups.setdefault(r["point_id"], {"point_id": r["point_id"], "point": r["point"], "rows": [], "counts": {k: 0 for k in NAMES}})
        g["rows"].append(r)
        g["counts"][r["state"]] += 1
    return sorted(groups.values(), key=lambda g: g["point"])


def waiting_count(conn) -> int:
    """«Возвраты ждут письма» (the Home's «Что сделать»): on the return, not agreed, no letter about it since it came to its stage. One query."""
    stage_ids = _return_stage_ids(conn)
    if not stage_ids:
        return 0
    keys = ",".join("?" * len(LETTER_KEYS))
    return conn.execute(
        "SELECT COUNT(*) FROM order_card c WHERE c.stage_id IN (%s) AND COALESCE(c.point_id, 0) != 0 AND NOT EXISTS (SELECT 1 FROM oth_return_plan p WHERE p.order_id = c.id) "
        "AND NOT EXISTS (SELECT 1 FROM supplier_mail m WHERE m.status = 'sent' AND m.template IN (%s) AND m.created_at >= c.entered_at "
        "AND (m.order_id = c.id OR m.id IN (SELECT l.mail_id FROM supplier_mail_link l WHERE l.order_id = c.id)))"
        % (",".join("?" * len(stage_ids)), keys), stage_ids + list(LETTER_KEYS)).fetchone()[0]


# ---- the letter of a point ---------------------------------------------------------------------------------------------------------------

def _items(card: dict) -> str:
    from .orders import POINT_GOODS
    lines = []
    for i in card.get("items") or []:
        if int(i.get("qty") or 0) < 1:
            continue
        code = "" if i.get("goods_id") == POINT_GOODS else (i.get("code") or i.get("goods_id") or "")
        lines.append("   - %s%s — %d шт" % (i.get("name") or "", " (код %s)" % code if code else "", int(i["qty"])))
    return "\n".join(lines) or "   - позиций нет"


def _label(card: dict) -> str:
    return "заказ %s" % (card.get("webmim_number") or "№%d" % card["id"])


def letter_values(conn, cards: List[dict], now: datetime) -> Dict[str, str]:
    from . import order_oth, order_templates
    first = order_templates.values(conn, cards[0], now.isoformat(timespec="seconds")) if cards else {}
    blocks = ["%d. %s\n%s" % (n, _label(c), _items(c)) for n, c in enumerate(cards, start=1)]
    day = order_oth.next_return_date(now)
    return {"point": str(first.get("point") or ""), "point_address": str(first.get("point_address") or ""), "orders_list": "\n\n".join(blocks),
            "orders_count": str(len(cards)) if cards else "", "pickup_date": "%s (%s)" % (day[8:10] + "." + day[5:7], order_oth.WEEKDAYS[date.fromisoformat(day).weekday()])}


def letter(conn, cards: List[dict], now: datetime) -> dict:
    """The letter of the template supplier_mail.RETURNS for these orders of one point: {"subject", "body", "missing", "template"}."""
    from . import supplier_mail as mail
    item = mail.template(conn, mail.RETURNS)
    data = letter_values(conn, cards, now)
    subject, m1 = mail.fill_with(item["subject"], data, mail.RETURNS_VARS)
    body, m2 = mail.fill_with(item["body"], data, mail.RETURNS_VARS)
    return {"subject": subject, "body": body, "missing": list(dict.fromkeys(m1 + m2)), "template": item}


def to_ask(items: List[dict], point_id: int) -> List[dict]:
    """The orders of a point a letter asks about: not agreed yet (waiting for a letter, or a letter went and no answer)."""
    return [r for r in items if r["point_id"] == point_id and r["state"] in (WAIT, MAILED)]


def _draft_row(row) -> dict:
    keys = ("id", "point_id", "created_at", "created_by", "updated_at", "orders", "status", "mail_id", "done_at", "done_by")
    d = dict(zip(keys, row))
    try:
        d["orders"] = [int(x) for x in json.loads(d["orders"] or "[]")]
    except (ValueError, TypeError):
        d["orders"] = []
    return d


_DRAFT_SQL = "SELECT id, point_id, created_at, created_by, updated_at, orders, status, mail_id, done_at, done_by FROM supplier_return_draft"


def get_draft(conn, draft_id) -> Optional[dict]:
    row = conn.execute(_DRAFT_SQL + " WHERE id = ?", (int(draft_id),)).fetchone()
    return _draft_row(row) if row else None


def open_drafts(conn) -> Dict[int, dict]:
    """point → its open draft (at most one a point)."""
    return {d["point_id"]: d for d in (_draft_row(r) for r in conn.execute(_DRAFT_SQL + " WHERE status = ? ORDER BY id", (DRAFT,)))}


def make_draft(conn, items: List[dict], point_id: int, now: str, author: str) -> Optional[int]:
    """The draft of a point with its orders to ask about (to_ask); the open draft of the point is refreshed (one a point). None — nothing
    to ask about. Never sends anything."""
    ids = [r["card"]["id"] for r in to_ask(items, point_id)]
    if not ids:
        return None
    found = open_drafts(conn).get(point_id)
    if found is not None:
        conn.execute("UPDATE supplier_return_draft SET orders = ?, updated_at = ? WHERE id = ? AND status = ?",
                     (json.dumps(ids), now, found["id"], DRAFT))
        draft_id = found["id"]
    else:
        draft_id = conn.execute("INSERT INTO supplier_return_draft (point_id, created_at, created_by, updated_at, orders, status) "
                                "VALUES (?,?,?,?,?,?)", (point_id, now, author, now, json.dumps(ids), DRAFT)).lastrowid
    store.write_audit(conn, now, author, ACTION_DRAFT, {"do": "make", "id": draft_id, "point": point_id, "orders": ids})
    conn.commit()
    return draft_id


def drop_draft(conn, draft_id, now: str, author: str) -> bool:
    if conn.execute("UPDATE supplier_return_draft SET status = ?, done_at = ?, done_by = ? WHERE id = ? AND status = ?",
                    (DROPPED, now, author, int(draft_id), DRAFT)).rowcount != 1:
        conn.rollback()
        return False
    store.write_audit(conn, now, author, ACTION_DRAFT, {"do": "drop", "id": int(draft_id)})
    conn.commit()
    return True


def draft_cards(conn, draft: dict) -> List[dict]:
    """The orders of a draft still on the return (an order agreed or gone meanwhile is left out)."""
    out = []
    for card_id in draft["orders"]:
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            continue
        if card["stage"].get("code") in (orders.RETURN_AGREE, orders.RETURN_GIVEN) and card.get("point_id") == draft["point_id"]:
            out.append(card)
    return out


def send_draft(conn, box, draft_id, subject, body, form, now: str, author: str) -> dict:
    """«Проверить и отправить»: the letter as the person left it, from the box and to the recipients picked (mail_book: the defaults of
    «order»), kept in «Письма» and in the journal of each order. The draft is closed only when the letter went. supplier_mail.MailError /
    ReturnsError: nothing sent."""
    from . import supplier_mail as mail
    draft = get_draft(conn, draft_id)
    if draft is None or draft["status"] != DRAFT:
        raise ReturnsError("Черновика нет или его уже отправили: обновите страницу.")
    cards = draft_cards(conn, draft)
    if not cards:
        raise ReturnsError("В черновике не осталось заказов на возврате: соберите письмо заново.")
    # the draft is taken first (a second tab or press waits for nothing and sends nothing), given back when the letter did not go
    if conn.execute("UPDATE supplier_return_draft SET status = ? WHERE id = ? AND status = ?", (SENDING, draft["id"], DRAFT)).rowcount != 1:
        conn.rollback()
        raise ReturnsError("Это письмо уже отправляется или отправлено: обновите страницу.")
    conn.commit()
    try:
        got = mail.send(conn, box, key=mail.RETURNS, subject=subject, body=body, now=now, author=author, purpose="order", form=form,
                        order_ids=[c["id"] for c in cards], point_id=draft["point_id"])
    except Exception as err:
        conn.rollback()
        if not str(err).startswith("Письмо УШЛО"):          # supplier_mail.GONE_UNSAVED: the letter went — the draft is never sent again
            conn.execute("UPDATE supplier_return_draft SET status = ? WHERE id = ? AND status = ?", (DRAFT, draft["id"], SENDING))
            conn.commit()
        raise
    try:
        if got["ok"]:
            conn.execute("UPDATE supplier_return_draft SET status = ?, mail_id = ?, done_at = ?, done_by = ? WHERE id = ?",
                         (SENT, got["id"], now, author, draft["id"]))
        else:
            conn.execute("UPDATE supplier_return_draft SET status = ? WHERE id = ?", (DRAFT, draft["id"]))
        conn.commit()
    except sqlite3.Error:
        conn.rollback()                                   # the letter is kept in «Письма» either way; the draft stays «sending»
    got["orders"] = [c["id"] for c in cards]
    return got


# ---- the schedule of the drafts ------------------------------------------------------------------------------------------------------------

def schedule(conn) -> dict:
    raw = store.get_state(conn, SCHEDULE_KEY)
    try:
        got = json.loads(raw) if raw else {}
    except ValueError:
        got = {}
    out = dict(DEFAULT)
    out.update({k: v for k, v in got.items() if k in DEFAULT})
    if out["mode"] not in MODES:
        out["mode"] = DEFAULT["mode"]
    return out


def save_schedule(conn, form, now: str, author: str) -> dict:
    mode = str(form.get("mode") or "")
    if mode not in MODES:
        raise ReturnsError("Выберите, как часто собирать черновики.")
    at = str(form.get("time") or "").strip()
    if not TIME.match(at):
        raise ReturnsError("Время — в виде ЧЧ:ММ, например 10:00.")
    weekday = str(form.get("weekday") or "0")
    if not weekday.isdigit() or int(weekday) > 6:
        raise ReturnsError("Выберите день недели.")
    days = str(form.get("days") or "7").strip()
    if not days.isdigit() or not 1 <= int(days) <= DAYS_MAX:
        raise ReturnsError("Каждые N дней: от 1 до %d." % DAYS_MAX)
    new = {"mode": mode, "weekday": int(weekday), "time": at, "days": int(days)}
    old = schedule(conn)
    if new == old:
        return new
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (SCHEDULE_KEY, json.dumps(new)))
    if new["mode"] != old["mode"] or new.get("days") != old.get("days"):
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (LAST_KEY, now))   # a new rhythm starts from now
    store.write_audit(conn, now, author, ACTION_SCHEDULE, {"from": describe(old), "to": describe(new)})
    conn.commit()
    return new


def describe(s: dict) -> str:
    if s["mode"] == "off":
        return "выключено"
    if s["mode"] == "weekly":
        return "раз в неделю: %s в %s" % (WEEKDAYS[int(s["weekday"])], s["time"])
    if s["mode"] == "every":
        return "каждые %d дн. в %s" % (int(s["days"]), s["time"])
    return "каждый день в %s" % s["time"]


def _at(day: date, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(day, datetime.min.time()).replace(hour=h, minute=m)


def latest_slot(s: dict, now: datetime, last: Optional[datetime]) -> Optional[datetime]:
    """The latest moment ≤ now the schedule asks for drafts; None — none (off, or every N days not yet due)."""
    if s["mode"] == "off":
        return None
    if s["mode"] == "daily":
        slot = _at(now.date(), s["time"])
        return slot if slot <= now else slot - timedelta(days=1)
    if s["mode"] == "weekly":
        day = now.date() - timedelta(days=(now.weekday() - int(s["weekday"])) % 7)
        slot = _at(day, s["time"])
        return slot if slot <= now else slot - timedelta(days=7)
    if last is None:                                                   # every N days, never ran: today at the time
        slot = _at(now.date(), s["time"])
        return slot if slot <= now else None
    slot = _at(last.date() + timedelta(days=int(s["days"])), s["time"])
    return slot if slot <= now else None


def next_slot(s: dict, now: datetime, last: Optional[datetime]) -> Optional[datetime]:
    if s["mode"] == "off":
        return None
    if s["mode"] == "daily":
        slot = _at(now.date(), s["time"])
        return slot if slot > now else slot + timedelta(days=1)
    if s["mode"] == "weekly":
        day = now.date() + timedelta(days=(int(s["weekday"]) - now.weekday()) % 7)
        slot = _at(day, s["time"])
        return slot if slot > now else slot + timedelta(days=7)
    base = now.date() if last is None else last.date() + timedelta(days=int(s["days"]))
    slot = _at(base, s["time"])
    while slot <= now:
        slot += timedelta(days=int(s["days"]))
    return slot


def _last(conn) -> Optional[datetime]:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (LAST_KEY,)).fetchone()
    try:
        return datetime.fromisoformat(row[0]) if row and row[0] else None
    except ValueError:
        return None


def tick(conn, now: datetime) -> List[int]:
    """orders-tick (hourly): the slot of the schedule came and was not served — a draft for every point with a return waiting for a
    letter (its open draft refreshed). Nothing is sent. Returns the drafts made or refreshed."""
    s = schedule(conn)
    last = _last(conn)
    if last is None:                                       # the first run (after the update): the rhythm starts now, no draft at once
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (LAST_KEY, now.isoformat(timespec="seconds")))
        conn.commit()
        return []
    slot = latest_slot(s, now, last)
    if slot is None or (last is not None and slot <= last):
        return []
    stamp = now.isoformat(timespec="seconds")
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (LAST_KEY, slot.isoformat(timespec="seconds")))
    conn.commit()
    items = rows(conn, now.date().isoformat())
    made = []
    for point_id in sorted({r["point_id"] for r in items if r["state"] == WAIT and r["point_id"]}):
        got = make_draft(conn, items, point_id, stamp, AUTO)
        if got:
            made.append(got)
    return made
