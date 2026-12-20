"""The news that go to the office's Telegram even while only the critical ones go there (critical.TELEGRAM_ONLY_CRITICAL; the owner 2026-12-07):
a client handed over by a point (chat_handover: a chat, a call, the form of «Рабочее место», the VK command) and a new B2B order (the client's
catalog); and «Списание КМ» (km_auto: the file of the schedule and the reminders, the owner 2026-12-08:
nothing forgotten). The panel never calls them critical: «Настройки → Уведомления» shows each as its own switch (on unless switched off).

Who: chat_handover.recipients — the owner's login of the alerts and every active owner, partner and operator (chats); in Telegram only who
has a chat bound (order_notify.tell_people: never a client; a point is not among them). Once: a mark per kind (app_state) moves before the
sending, from the value read, so of two callers at once (the panel right after the press, the minute of the chats) only one sends; a failed
sending is printed, not repeated. Nothing here raises."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import connections, store
from .transport import Transport, urllib_transport

# kind -> its name in «Настройки → Уведомления»
KINDS: Dict[str, str] = {"handover": "Точка передала клиента", "b2b_order": "Новый B2B-заказ",
                         "km": "Списание КМ: файл на списание и напоминания"}
# kind -> who gets it (the line of «Настройки → Уведомления»); «km» is sent by km_auto (cli._km_auto), not by tell_new (no SOURCES row)
WHO: Dict[str, str] = {"km": "администратору"}
SETTING = "telegram_users"         # order_notify.KIND: the chats of the panel users live in this setting
OFF_KEY = "news_off"               # {kind: True} of the kinds switched off; none: all on
UPTO = "telegram_news_upto:"       # app_state: "<UPTO><kind>" -> the last id passed on
FRESH = timedelta(minutes=30)      # the first run (no mark yet) passes on what is younger than this, never the past


def is_on(conn, kind: str) -> bool:
    off = connections.get_config(conn, SETTING, 0).get(OFF_KEY)
    return not (isinstance(off, dict) and off.get(kind))


def set_on(conn, kind: str, on: bool, now: str, author: str) -> None:
    if kind not in KINDS:
        raise ValueError(kind)
    config = connections.get_config(conn, SETTING, 0)
    off = dict(config.get(OFF_KEY)) if isinstance(config.get(OFF_KEY), dict) else {}
    if on:
        off.pop(kind, None)
    else:
        off[kind] = True
    connections.set_config(conn, SETTING, 0, {**config, OFF_KEY: off}, now, author)
    store.write_audit(conn, now, author, "telegram_news", {"kind": kind, "on": bool(on)})


def switches(conn) -> List[dict]:
    return [{"kind": k, "name": v, "on": is_on(conn, k), "who": WHO.get(k, "администраторам и операторам")} for k, v in KINDS.items()]


def _base(conn, base: str = "") -> str:
    return (base or store.get_state(conn, "public_base") or "").rstrip("/")


def _handovers(conn, upto: int, top: int, base: str = "") -> List[Tuple[int, str, Tuple[str, ...]]]:
    from . import chat_handover
    base = _base(conn, base)
    out = []
    for hid, kind, chat_row, phone, need, point in conn.execute(
            "SELECT id, kind, chat_row, phone, need, point_name FROM chat_handover WHERE id > ? AND id <= ? ORDER BY id", (upto, top)):
        if chat_row:
            text = chat_handover.message(point, chat_row, base + "/chats/%d" % chat_row if base else "", hid)
        else:
            what = "; ".join(p for p in (connections.format_phone(phone) if phone else "", " ".join(str(need or "").split())[:300]) if p)
            text = "Точка «%s» передала клиента (%s, передача №%d)%s: возьмите его в работу.%s" % (
                point, chat_handover.KINDS.get(kind or "chat", kind), hid, ": " + what if what else "", (" " + base + "/handovers") if base else "")
        out.append((hid, text, ()))
    return out


def _b2b_orders(conn, upto: int, top: int, base: str = "") -> List[Tuple[int, str, Tuple[str, ...]]]:
    """The orders of the clients' catalog (shop_order) that lie in the funnel «B2B» (b2b_orders.in_b2b; none: «Передано с точки» as before)."""
    from . import b2b_orders, critical, order_arrive, orders
    base = _base(conn, base)
    out = []
    for (order_id,) in conn.execute("SELECT order_id FROM shop_order WHERE order_id > ? AND order_id <= ? ORDER BY order_id", (upto, top)):
        card = orders.get_card(conn, order_id)
        if card is None or not b2b_orders.in_b2b(conn, order_id) or order_arrive.is_rest(conn, order_id):
            continue
        text = b2b_orders.message(card, sum(i["qty"] * i["sale_unit"] for i in card["items"]), base + "/orders/%d" % order_id if base else "")
        # everything goes to Telegram (the setting off): the order's own alert reached its responsible there already (routes_shop._after_order)
        skip = (card.get("responsible") or "",) if critical.telegram_allowed(False) else ()
        out.append((order_id, text, skip))
    return out


# kind -> (SQL of the newest id, SQL of the newest id older than a moment, its rows)
SOURCES: Dict[str, Tuple[str, str, Callable]] = {
    "handover": ("SELECT COALESCE(MAX(id), 0) FROM chat_handover", "SELECT COALESCE(MAX(id), 0) FROM chat_handover WHERE at < ?", _handovers),
    "b2b_order": ("SELECT COALESCE(MAX(order_id), 0) FROM shop_order", "SELECT COALESCE(MAX(order_id), 0) FROM shop_order WHERE created_at < ?",
                  _b2b_orders),
}


def tell_new(conn, box, now: str, tg_http: Transport = urllib_transport, kinds: Optional[List[str]] = None, base: str = "") -> int:
    """Pass on the new handovers and B2B orders (`kinds`: these only) to the office's Telegram once. `base`: the panel's address for the
    links (else public_base). Returns how many. Never raises."""
    from . import chat_handover, order_notify
    passed = 0
    for kind in kinds or list(SOURCES):
        newest, older, rows_of = SOURCES[kind]
        try:
            top = int(conn.execute(newest).fetchone()[0])
            key = UPTO + kind
            upto = store.get_state(conn, key)
            if upto is None or upto == "":
                start = (datetime.fromisoformat(now[:19]) - FRESH).isoformat(timespec="seconds")
                conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (key, str(conn.execute(older, (start,)).fetchone()[0])))
                conn.commit()
                upto = store.get_state(conn, key)
            if top <= int(upto):
                continue
            if conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (str(top), key, upto)).rowcount != 1:
                conn.rollback()                                    # another caller took them
                continue
            conn.commit()
            if not is_on(conn, kind):
                continue
            rows = rows_of(conn, int(upto), top, base)
            people = chat_handover.recipients(conn)
        except Exception as err:                                  # noqa: BLE001 - printed, never a new alert
            _rollback(conn)
            print("Telegram «%s»: не проверено (%s)" % (KINDS[kind], type(err).__name__), file=sys.stderr)
            continue
        for _id, text, skip in rows:
            try:
                how = order_notify.tell_people(conn, box, people, text, tg_http=tg_http, now=now, skip_logins=skip, kind=kind)
                if "не отправлен" in how:
                    print("Telegram «%s»: %s" % (KINDS[kind], how), file=sys.stderr)
                passed += 1
            except Exception as err:                              # noqa: BLE001 - one news: the others still go
                _rollback(conn)
                print("Telegram «%s»: не отправлено (%s)" % (KINDS[kind], type(err).__name__), file=sys.stderr)
    return passed


def _rollback(conn) -> None:
    try:
        conn.rollback()
    except Exception:                                             # noqa: BLE001
        pass
