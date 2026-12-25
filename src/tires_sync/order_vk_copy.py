"""«Копия событий заказа в ВК точки» (the owner 2026-12-25): VK is the reserve copy of the work — if the panel goes down, the points and the
office go on in VK. When an order comes to the point («Товар на точке»), is given to the client («Выполнено»), is refused by the client at
the point («ОТКАЗ») or is given in part, the manager of the order's point gets a short line from the community, signed as the bot:
«(бот) Заказ №5284060: выдан клиенту. Юнона, ivan, 25.12 14:05». Any channel of the point (VK or the panel) as long as the point has its
VK bound and the key of the community is saved. Nothing goes to a client.

One place: orders.move_card after its commit (every button, the point's panel, the rules, the office) and order_partial.issue. Not for a bulk
move (no message for hundreds of orders at once) nor for the point's own command in VK (the bot has answered it there already).
Once per event: the row of order_vk_copy is its mark (key UNIQUE: the event, the order, its moment on the stage) and the random_id of VK
is made of it (vk_send.stable_id), so a second press, a retry or a second worker never sends twice. Sent at once inside a request of the
panel (the community's key and the transports of the app); elsewhere (the timers) the minute's cycle sends what waits (flush).
A failure of VK never breaks the press: a grey record of the order says it (a copy that went adds nothing to the feed). Switches: «Подключения → ВК» (each event, on by default),
with their history in «Журнал»."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional

from . import connections, store

log = logging.getLogger(__name__)

KIND = "vk_event_copy"                      # connection config (owner 0): {event: true/false}; missing — on (the owner asked for it on)
AUDIT = "vk_event_copy"                     # the audit's action of a change of the switches
EVENTS = (("at_point", "Заказ приехал на точку"), ("done", "Заказ выдан клиенту"), ("refuse", "Отказ клиента на точке"),
          ("partial", "Частичная выдача"))
WORDS = {"at_point": "приехал на точку", "done": "выдан клиенту", "refuse": "отказ клиента", "partial": "выдан частично"}
FROM_VK = "менеджер "                       # the author of a command the point wrote in VK (order_manager: «менеджер <точка>»)
FLUSH_HOURS = 24                            # what waits longer is not sent any more (a copy of a day ago helps nobody): «expired»


def settings(conn) -> Dict[str, bool]:
    config = connections.get_config(conn, KIND, 0)
    return {key: config.get(key, True) is not False for key, _ in EVENTS}


def save(conn, values: Dict[str, bool], now: str, author: str) -> List[dict]:
    """The switches as the form sent them; returns the changes ({"event", "title", "from", "to"}), written to «Журнал» with who and when."""
    before = settings(conn)
    after = {key: bool(values.get(key)) for key, _ in EVENTS}
    changes = [{"event": key, "title": title, "from": before[key], "to": after[key]} for key, title in EVENTS if before[key] != after[key]]
    if not changes:
        return []
    conn.execute("INSERT INTO connection (kind, owner_id, config) VALUES (?,0,?) ON CONFLICT(kind, owner_id) DO UPDATE SET config = excluded.config",
                 (KIND, json.dumps(after, ensure_ascii=False)))
    store.write_audit(conn, now, author, AUDIT, {"changes": changes})          # commits
    return changes


def history(conn, limit: int = 10) -> List[dict]:
    rows = conn.execute("SELECT at, author, detail FROM audit WHERE action = ? ORDER BY id DESC LIMIT ?", (AUDIT, limit)).fetchall()
    return [{"at": at, "author": who, "text": describe(json.loads(detail))} for at, who, detail in rows]


def describe(detail: dict) -> str:
    return "Копия событий заказа в ВК точки: " + "; ".join(
        "%s — %s" % (c.get("title", c.get("event", "?")), "включено" if c.get("to") else "выключено") for c in detail.get("changes") or [])


def _when(now: str) -> str:
    try:
        return datetime.fromisoformat(str(now)[:19]).strftime("%d.%m %H:%M")
    except ValueError:
        return str(now)[:16]


def event_of(was: str, to: str, refusal: bool) -> Optional[str]:
    if to == "at_point" and was != "at_point":
        return "at_point"
    if to == "done" and was != "done":
        return "done"
    if refusal and was == "at_point":
        return "refuse"
    return None


def on_moved(conn, card_id, was: str, to: str, now: str, author: str, refusal: bool = False, reason: str = "") -> None:
    """orders.move_card, after its commit. Never raises."""
    event = event_of(was or "", to or "", refusal)
    if event:
        record(conn, card_id, event, now, author, reason if event == "refuse" else "")


def on_partial(conn, card_id, got: int, total: int, now: str, author: str) -> None:
    """order_partial.issue, after its commit. Never raises."""
    record(conn, card_id, "partial", now, author, "%d шт из %d" % (got, total))


def record(conn, card_id, event: str, now: str, author: str, extra: str = "") -> None:
    """The copy of the event: written once (its mark), then sent when a sender is at hand. Never raises."""
    try:
        if not settings(conn).get(event) or str(author or "").startswith(FROM_VK):
            return
        from . import orders
        from .order_manager import label, signed
        card = orders.get_card(conn, card_id)
        point = card.get("point") or {}
        peer = str(point.get("vk_peer_id") or "").strip()
        if not peer:
            return
        text = signed("Заказ №%s: %s%s. %s, %s, %s" % (label(card), WORDS[event], " (%s)" % extra if extra else "", point.get("name") or "точка",
                                                        store.actor(author), _when(now)))
        key = "%s:%s:%s" % (event, int(card_id), now if event == "partial" else (card.get("entered_at") or now))
        made = conn.execute("INSERT OR IGNORE INTO order_vk_copy (key, order_id, event, at, peer_id, text, status) VALUES (?,?,?,?,?,?,'pending')",
                            (key, int(card_id), event, now, peer, text)).rowcount == 1
        conn.commit()
        if made:
            send = _panel_sender(conn)
            if send is not None:
                deliver(conn, key, send, now)
    except Exception:                                   # noqa: BLE001  the press is done; only the copy is lost
        conn.rollback()
        log.exception("the VK copy of the event %s of order %s", event, card_id)


def _panel_sender(conn) -> Optional[Callable]:
    """send(peer_id, text, random_id=) of the panel's request (its key and VK's transport, short timeout); None outside the panel."""
    try:
        from flask import current_app, has_app_context
    except ImportError:
        return None
    if not has_app_context():
        return None
    from . import vk_send
    from .transport import urllib_transport
    from .vk_point_fix import short_http
    config = current_app.config
    try:
        return vk_send.sender_for(conn, config.get("SECRET_BOX"), http=short_http(config.get("VK_HTTP") or urllib_transport))
    except Exception:                                   # noqa: BLE001  a key that cannot be read: it waits for the minute's cycle
        log.exception("the key of the VK community could not be read")
        return None


def deliver(conn, key: str, send: Callable, now: str) -> str:
    """Send the copy `key` once (taken first: pending → sending); only a failure is a grey record of the order. Never raises."""
    from . import orders, vk_send
    try:
        row = conn.execute("SELECT order_id, peer_id, text FROM order_vk_copy WHERE key = ?", (key,)).fetchone()
        if row is None or conn.execute("UPDATE order_vk_copy SET status = 'sending' WHERE key = ? AND status = 'pending'", (key,)).rowcount != 1:
            conn.commit()
            return ""
        conn.commit()
        order_id, peer, text = row
        try:
            send(peer, text, random_id=vk_send.stable_id("vk_copy:" + key))
        except Exception as err:                        # noqa: BLE001  VK refused or is out of reach
            why = str(err)[:200] or err.__class__.__name__
            conn.execute("UPDATE order_vk_copy SET status = 'error', error = ? WHERE key = ?", (why, key))
            orders.add_event(conn, order_id, now, "система", "notify", "Копия события в ВК точки не отправлена: %s" % why, level="grey")
            conn.commit()
            return "error"
        conn.execute("UPDATE order_vk_copy SET status = 'sent', error = '' WHERE key = ?", (key,))   # no record of its own: the feed
        conn.commit()                                                                               # of the order stays as it was
        return "sent"
    except Exception:                                   # noqa: BLE001
        conn.rollback()
        log.exception("the VK copy %s", key)
        return "error"


def flush(conn, send: Optional[Callable], now: str) -> int:
    """The minute's cycle: the copies made outside the panel are sent; older than FLUSH_HOURS — «expired». Returns how many went."""
    try:
        edge = (datetime.fromisoformat(str(now)[:19]) - timedelta(hours=FLUSH_HOURS)).isoformat(timespec="seconds")
    except ValueError:
        return 0
    conn.execute("UPDATE order_vk_copy SET status = 'expired' WHERE status = 'pending' AND at < ?", (edge,))
    conn.commit()
    if send is None:
        return 0
    keys = [r[0] for r in conn.execute("SELECT key FROM order_vk_copy WHERE status = 'pending' ORDER BY at LIMIT 20")]
    return sum(1 for key in keys if deliver(conn, key, send, now) == "sent")
