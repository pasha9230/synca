"""The buyer of an order made in the bot is told in the bot when his order reaches a key stage (the owner 2026-12-10): «оформлен у
поставщика» (the role «Заказ оформлен» or «Едет на точку»), «приехал на точку — можно забирать, адрес» («На точке»), «выдан»
(«Выполнено»). «Принят» is the answer to «Подтвердить» itself (bot_order.confirm).

Every minute (chats-sync → tick): the orders of bot_order whose stage is further than the step told last; one message per step, only
the furthest one when the order jumped (no «оформлен» after «приехал»); a step back and forward again never repeats. The texts are of
«Шаблонов сообщений» («Клиенту в бот: …»): switched off — nothing goes, the step counts as passed. A message the messenger did not
take is tried again on the next ticks (TRIES in all), then left; it never stops anything else (the order, the stages, the other
orders). Each attempt is in the journal of the dialog («Чаты → Бот») and in «Уведомления клиенту» of the order."""
from __future__ import annotations

import logging
from typing import Callable, Dict, Optional

from . import bot

log = logging.getLogger(__name__)

RANK = {"placed": 1, "moving": 1, "at_point": 2, "done": 3}       # the stage's role → the step told
STATUS = {1: "processing", 2: "ready", 3: "done"}                  # the step → the buyer's status (site_api.BUYER_STATUS) of the notice
TRIES = 3
BATCH = 50
KEEP_DAYS = 60                                                     # older orders are not told any more (a stage set long after)


def _key(rank: int) -> str:
    from . import message_texts
    return {1: message_texts.BOT_PLACED, 2: message_texts.BOT_ARRIVED, 3: message_texts.BOT_DONE}[rank]


def text_of(conn, order_id: int, rank: int, now: str) -> str:
    from . import message_texts, order_templates, orders
    values = order_templates.values(conn, orders.get_card(conn, order_id), now)
    lines = [l.rstrip() for l in message_texts.text(conn, _key(rank), **values).split("\n")]
    return "\n".join(l for l in lines if l.strip(" ,:")).strip()


def tick(conn, now: str, sender_for: Callable[[str], Optional[bot.Sender]]) -> Dict[str, int]:
    """{"sent", "failed", "skipped"} of this pass."""
    from datetime import datetime, timedelta
    from . import message_texts, site_api
    done = {"sent": 0, "failed": 0, "skipped": 0}
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT b.token, b.order_id, b.told, b.tries, s.code, d.id, d.transport, d.chat_id FROM bot_order b "
        "JOIN order_card c ON c.id = b.order_id JOIN order_stage s ON s.id = c.stage_id JOIN bot_dialog d ON d.id = b.dialog_id "
        "WHERE b.order_id > 0 AND b.told < 3 AND b.created_at >= ? ORDER BY b.created_at LIMIT ?", (since, BATCH * 4)).fetchall()
    senders: Dict[str, Optional[bot.Sender]] = {}
    handled = 0
    for token, order_id, told, tries, code, dialog_id, transport, chat_id in rows:
        rank = RANK.get(code or "", 0)
        if rank <= int(told or 0):
            continue
        if handled >= BATCH:
            break
        handled += 1
        try:
            if not message_texts.enabled(conn, _key(rank)):
                conn.execute("UPDATE bot_order SET told = ?, tries = 0 WHERE token = ?", (rank, token))
                conn.commit()
                done["skipped"] += 1
                continue
            if transport not in senders:
                senders[transport] = sender_for(transport)
            send = senders[transport]
            if send is None:                                       # the bot of that messenger is off: waits (the order is not lost)
                continue
            text = text_of(conn, order_id, rank, now)
            sent = bot.deliver(conn, {"id": dialog_id, "chat_id": chat_id, "transport": transport}, [{"text": text, "order_id": order_id}], send, now)
            last = sent or int(tries or 0) + 1 >= TRIES
            if last:
                conn.execute("UPDATE bot_order SET told = ?, tries = 0 WHERE token = ?", (rank, token))
                site_api.add_notices(conn, order_id, [{"channel": transport, "status": STATUS[rank], "delivered": bool(sent), "at": now}], now,
                                     source="bot", author="bot")
            else:
                conn.execute("UPDATE bot_order SET tries = tries + 1 WHERE token = ?", (token,))
            conn.commit()
            done["sent" if sent else "failed"] += 1
        except Exception:                                          # one order never stops the others
            conn.rollback()
            log.exception("the bot's notice of order %s failed", order_id)
            done["failed"] += 1
    return done


def senders(conn, box, http) -> Callable[[str], Optional[bot.Sender]]:
    """The senders of the bots (None while that bot is off or has no token)."""
    from . import bot_max, bot_telegram

    def pick(transport):
        if transport == "tg":
            return bot_telegram.sender(conn, box, http)
        if transport == "max":
            return bot_max.sender(conn, box, http)
        return None
    return pick

