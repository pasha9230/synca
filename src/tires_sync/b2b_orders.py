"""«Заказы» → вкладка «B2B» (the owner 2026-12-07, «Панель B2B»): the orders of the funnel «B2B» (order_channel.b2b_pipeline: the orders of
the clients' catalog /shop, and what the office moved there). «B2C» is every other funnel, as «Заказы» was.

«Новый» (not processed yet): an open order of «B2B», not an empty blank, on its first stage (role «new», «Новый B2B-заказ») or with no
responsible. It is lit on the tab (bright, with the count), in the menu «Заказы» (the count), on the board and the list, and in the bell of
the office (bell_rows) until a person moves it on and somebody answers for it.

A new order of the catalog is told to the office the way of «Передать клиента» (chat_handover): every active owner / partner / operator
(chat_handover.recipients: the owner's login of the alerts first) gets a Telegram message (routes_shop → telegram_news: also while only
the critical go to Telegram, the owner 2026-12-07; its own switch in «Настройки → Уведомления»). No task (the owner 2026-12-07). Money, stages and rules are not touched."""
from __future__ import annotations

import logging
from typing import Dict, List, Optional

TITLE = "Новый B2B-заказ"
log = logging.getLogger("tires_sync.orders")


def pipeline(conn) -> Optional[int]:
    """The funnel «B2B» if it is there (order_channel.b2b_pipeline)."""
    from . import order_channel
    return order_channel.b2b_pipeline(conn)


def fresh(conn, pid: Optional[int] = None) -> List[dict]:
    """The new orders of «B2B» (open, not an empty blank; on its first stage or nobody answers for them), oldest first: [{"id", "client", "at"}]."""
    from . import orders
    pid = pipeline(conn) if pid is None else pid
    if pid is None:
        return []
    rows = conn.execute("SELECT c.id, c.client_name, c.client_phone, c.created_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                        "WHERE s.pipeline_id = ? AND s.kind = 'open' AND (s.role = 'new' OR COALESCE(c.responsible, '') = '') "
                        "AND NOT (" + orders.EMPTY_SQL + ") ORDER BY c.id", (pid,)).fetchall()
    return [{"id": r[0], "client": r[1] or r[2] or "", "at": r[3] or ""} for r in rows]


def fresh_ids(conn) -> set:
    return {row["id"] for row in fresh(conn)}


def in_b2b(conn, card_id) -> bool:
    pid = pipeline(conn)
    if pid is None:
        return False
    row = conn.execute("SELECT s.pipeline_id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (card_id,)).fetchone()
    return bool(row) and row[0] == pid


def recipients(conn) -> List[str]:
    """Whom a new B2B order goes to: the same people as a client a point handed over (chat_handover.recipients)."""
    from . import chat_handover
    return chat_handover.recipients(conn)


def message(card: dict, total: int, link: str = "") -> str:
    """The Telegram text to the office (one text per order: order_notify.tell_people does not repeat it within the hour)."""
    who = card.get("client_name") or card.get("client_phone") or "клиент"
    from . import orders
    by = " Оформил сотрудник: %s." % card["created_by"] if orders.acting(card.get("created_by")) else ""     # «Работать как клиент»
    return "Новый B2B-заказ №%d из каталога клиента: %s, сумма %s ₽.%s Возьмите его в работу.%s" % (
        int(card["id"]), who, "{:,}".format(int(total)).replace(",", " "), by, (" " + link) if link else "")


def bell_rows(conn, login: str) -> List[dict]:
    """The bell of the office (order_alerts.all_rows): a yellow row per new B2B order for recipients() and both owners; it goes out by
    itself once the order leaves the first stage. Its trouble never takes the bell down."""
    from . import order_alerts
    try:
        found = fresh(conn)
        if not found or login not in set(recipients(conn)) | set(order_alerts.owner_people(conn)):
            return []
        return [{"id": "b2b-%d" % o["id"], "order_id": None, "chat_row": None, "client": o["client"], "at": o["at"], "author": "",
                 "kind": "b2b_new", "level": "yellow", "more": 0, "title": TITLE, "href": "/orders/%d" % o["id"],
                 "text": "Заказ №%d из каталога клиента%s ждёт, когда его возьмут в работу (на первом этапе или без ответственного)." % (o["id"], (" (%s)" % o["client"]) if o["client"] else "")}
                for o in found]
    except Exception:                                                            # noqa: BLE001 - the bell must stay
        log.exception("the B2B rows failed")
        return []


def tabs(conn, funnel: int) -> Optional[Dict]:
    """The tabs «B2C» / «B2B» of «Заказы» (None while there is no «B2B»): which one is open, the funnel of each, the count of new ones."""
    from . import orders
    pid = pipeline(conn)
    if pid is None:
        return None
    return {"b2b": pid, "b2c": orders.DEFAULT_PIPELINE, "on": "b2b" if funnel == pid else "b2c", "new": len(fresh(conn, pid))}
