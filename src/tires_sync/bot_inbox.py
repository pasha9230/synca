"""The incoming updates of the bot's webhooks (Telegram, Max), kept until they are answered (2026-12-26).

Why: the webhook answers «200» at once and the answer is made in a thread after it (panel/routes_bot.after_answer). A thread that fails,
or a panel restarted in the middle (a deploy: up to 8 a day), lost the message for good — the messenger does not repeat an update it got
«200» for, and the mark «already taken» (bot_seen) was set before the answer. 23–25.12 four messages were lost so.

Now: the update is kept here before «200» (state 'new'; a repeat of the messenger finds its row and is not answered twice). The thread
takes it by a compare-and-set ('new' → 'busy') and marks it 'done' only after the answer. The panel's timer (routes_bot.redeliver,
every minute) answers once the ones left 'new' or 'busy' too long — not older than REDELIVER_MINUTES; the older ones are 'skipped', in the
journal («bot_lost») and in the bell of the people of the bot's requests. The text of a row is removed once done or skipped; the rows go
after KEEP_DAYS. New table only (store.SCHEMA)."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from . import store

# An answer later than this would only puzzle the buyer (he has written again or gone): such a message is shown to a person instead.
REDELIVER_MINUTES = 15
STALE_SECONDS = 600          # a row 'busy'/'sending' untouched this long: its thread died (a restart). The thread touches it before each
                             # send (a slow Telegram: up to 30 s a call); another worker (the lock is per process) never takes a live one
GRACE_SECONDS = 20           # a fresh 'new' row is its webhook thread's: the timer leaves it alone this long
MAX_TRIES = 3                # an update whose answer fails every time is not tried forever
BATCH = 20                   # the timer: at most this many a run (HANDOFF §7: small portions a run)
KEEP_DAYS = 2


def _at(now: str, **delta) -> str:
    return (datetime.fromisoformat(now[:19]) - timedelta(**delta)).isoformat(timespec="seconds")


def key_of(update_id, raw: dict) -> str:
    """The id of an update; none (Max sometimes) — the hash of its body, so a repeat of the same body is still the same update."""
    uid = str(update_id or "")
    if uid:
        return uid[:64]
    body = json.dumps(raw, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return "h:" + hashlib.sha256(body).hexdigest()[:40]


def put(conn, transport: str, update_id: str, update: dict, now: str) -> bool:
    """Keep an incoming update. True — new (to be answered); False — the messenger repeated one already kept (nothing to do)."""
    conn.execute("DELETE FROM bot_inbox WHERE at < ?", (_at(now, days=KEEP_DAYS),))
    conn.execute("DELETE FROM bot_seen WHERE at < ?", (_at(now, days=KEEP_DAYS),))
    if conn.execute("INSERT OR IGNORE INTO bot_seen (transport, update_id, at) VALUES (?,?,?)",
                    (transport, update_id[:64], now[:19])).rowcount == 0:   # atomic: of a worker before the switch of versions and one after,
        conn.commit()                                                          # only one takes it — never a second answer
        return False
    made = conn.execute("INSERT OR IGNORE INTO bot_inbox (transport, update_id, at, body) VALUES (?,?,?,?)",
                        (transport, update_id, now[:19], json.dumps(update, ensure_ascii=False))).rowcount == 1
    conn.commit()
    return made


def claim(conn, transport: str, update_id: str, now: str) -> Optional[Tuple[str, dict]]:
    """Take an update to answer (compare-and-set: of two takers only one gets it). ('new', the update) — to answer from the start; ('sending',
    {chat, dialog, outs, sent}) — the engine had answered (the order made, the state saved) and the sending was cut: only the rest is sent.
    None — taken by another, done, given up."""
    got = conn.execute("UPDATE bot_inbox SET state = CASE WHEN state = 'sending' THEN 'sending' ELSE 'busy' END, taken_at = ?, tries = tries + 1 "
                       "WHERE transport = ? AND update_id = ? AND tries < ? AND (state = 'new' OR (state IN ('busy', 'sending') AND taken_at < ?))",
                       (now[:19], transport, update_id, MAX_TRIES, _at(now, seconds=STALE_SECONDS))).rowcount == 1
    conn.commit()
    if not got:
        return None
    row = conn.execute("SELECT state, body FROM bot_inbox WHERE transport = ? AND update_id = ?", (transport, update_id)).fetchone()
    try:
        body = json.loads(row[1]) if row and row[1] else None
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return None
    return ("sending" if row[0] == "sending" else "new"), body


def sending(conn, transport: str, update_id: str, d: dict, outs: list, clock, sent: int = 0):
    """The engine has answered (bot.handle committed: an order is made once, the state saved): the answers are kept here before the first
    goes, and each one tried is counted — a restart in the middle sends only the rest (never the engine again: no second order, no answer
    twice). `clock()` — the time now (local_iso): the row is touched before each send, so a slow sending is never taken as dead.
    Returns (touch, one_more): touch() before a send, one_more() after it.
    On purpose «sent» grows AFTER a send: a kill between Telegram's «ok» and this count sends that one answer again on the restart (a rare
    double), the other way round it would be lost for good — an answer twice is better than none."""
    progress = {"chat": str(d["chat_id"]), "dialog": int(d["id"]), "outs": outs, "sent": sent}

    def save() -> None:
        conn.execute("UPDATE bot_inbox SET state = 'sending', body = ?, taken_at = ? WHERE transport = ? AND update_id = ?",
                     (json.dumps(progress, ensure_ascii=False, default=str), str(clock())[:19], transport, update_id))
        conn.commit()
    save()

    def touch() -> None:
        conn.execute("UPDATE bot_inbox SET taken_at = ? WHERE transport = ? AND update_id = ?", (str(clock())[:19], transport, update_id))
        conn.commit()

    def one_more() -> None:
        progress["sent"] += 1
        save()
    return touch, one_more


def done(conn, transport: str, update_id: str, now: str) -> None:
    """Answered: never again; the text is not kept."""
    conn.execute("UPDATE bot_inbox SET state = 'done', done_at = ?, body = '' WHERE transport = ? AND update_id = ?",
                 (now[:19], transport, update_id))
    conn.commit()


def release(conn, transport: str, update_id: str) -> None:
    """The answer failed (an error): back to 'new' for the timer (at most MAX_TRIES tries in all)."""
    conn.execute("UPDATE bot_inbox SET state = 'new' WHERE transport = ? AND update_id = ? AND state = 'busy'", (transport, update_id))
    conn.execute("UPDATE bot_inbox SET taken_at = '' WHERE transport = ? AND update_id = ? AND state = 'sending'", (transport, update_id))
    conn.commit()


def due(conn, now: str) -> List[Tuple[str, str]]:
    """(transport, update id) the timer answers: left 'new' past the grace, or 'busy' too long; fresh enough; tries left."""
    return [(r[0], r[1]) for r in conn.execute(
        "SELECT transport, update_id FROM bot_inbox WHERE at >= ? AND tries < ? AND ((state = 'new' AND at <= ?) "
        "OR (state IN ('busy', 'sending') AND taken_at < ?)) ORDER BY at, rowid LIMIT ?",
        (_at(now, minutes=REDELIVER_MINUTES), MAX_TRIES, _at(now, seconds=GRACE_SECONDS), _at(now, seconds=STALE_SECONDS), BATCH))]


def expire(conn, now: str, event_of) -> List[dict]:
    """The updates given up — older than REDELIVER_MINUTES or out of tries, not answered — become 'skipped' (compare-and-set: one taker
    each). Returns them ({transport, chat, text}) for the journal; `event_of(transport, update)` → (chat id, event) or None."""
    old, stale = _at(now, minutes=REDELIVER_MINUTES), _at(now, seconds=STALE_SECONDS)
    rows = conn.execute("SELECT transport, update_id, body, state FROM bot_inbox WHERE (at < ? OR tries >= ?) "
                        "AND (state = 'new' OR (state IN ('busy', 'sending') AND taken_at < ?)) ORDER BY at, rowid LIMIT ?",
                        (old, MAX_TRIES, stale, BATCH * 5)).fetchall()
    lost = []
    for transport, update_id, body, was in rows:
        got = conn.execute("UPDATE bot_inbox SET state = 'skipped', done_at = ?, body = '' WHERE transport = ? AND update_id = ? "
                           "AND (state = 'new' OR (state IN ('busy', 'sending') AND taken_at < ?))", (now[:19], transport, update_id, stale)).rowcount == 1
        if not got:
            continue
        try:
            raw = json.loads(body) if body else None
            if isinstance(raw, dict) and "outs" in raw:          # cut while sending: the buyer's text is in the dialog already
                found = (raw.get("chat") or "", {})
            else:
                found = event_of(transport, raw) if raw else None
        except Exception:                                   # noqa: BLE001 — an odd body is still counted
            found = None
        chat, event = (found[0], found[1]) if found else ("", {})
        lost.append({"transport": transport, "chat": str(chat), "text": str(event.get("text") or event.get("label") or ""),
                     "noted": was != "new"})          # 'busy'/'sending': bot.handle has the buyer's message in the dialog already
    conn.commit()
    return lost


def tell_lost(conn, lost: List[dict], now: str) -> None:
    """The messages given up: the text in the buyer's dialog («Чаты → Бот», when there is one), the journal and the bell of the people of
    the bot's requests — a person answers by hand."""
    if not lost:
        return
    from . import bot, critical
    dialogs = []
    for item in lost:
        row = conn.execute("SELECT id FROM bot_dialog WHERE transport = ? AND chat_id = ?", (item["transport"], item["chat"])).fetchone()
        if row is None:
            continue
        if row[0] not in dialogs:
            dialogs.append(row[0])
        if item["text"] or item["noted"]:
            if item["text"] and not item["noted"]:
                bot.note(conn, row[0], "in", item["text"], now)
            bot.note(conn, row[0], "out", "Бот не ответил на это сообщение (панель перезапускалась). Ответьте покупателю вручную.", now,
                     author="система", failed=True)
    where = sorted({bot.TRANSPORTS.get(i["transport"], i["transport"]) for i in lost})
    store.write_audit(conn, now, "bot", "bot_lost", {"count": len(lost), "where": where, "dialogs": dialogs})
    to = bot.recipients(conn)
    if to:
        critical.note(conn, to, "Бот (%s): %d сообщ. покупателей остались без ответа — панель перезапускалась. Ответьте вручную в «Чаты → Бот»%s."
                      % (", ".join(where), len(lost), (": диалоги №" + ", №".join(str(d) for d in dialogs)) if dialogs else ""), now)
    conn.commit()
