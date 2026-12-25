"""The buyer of an order made in the bot is told in the bot when his order reaches a key stage (the owner 2026-12-10): «оформлен у
поставщика» (the role «Заказ оформлен» or «Едет на точку»), «приехал на точку — можно забирать, адрес» («На точке»), «выдан»
(«Выполнено»). «Принят» is the answer to «Подтвердить» itself (bot_order.confirm).

Every minute (chats-sync → tick): the orders of bot_order whose stage is further than the step told last; one message per step, only
the furthest one when the order jumped (no «оформлен» after «приехал»); a step back and forward again never repeats. The texts are of
«Шаблонов сообщений» («Клиенту в бот: …»): switched off — nothing goes, the step counts as passed. A message the messenger did not
take is tried again on the next ticks (TRIES in all), then left; it never stops anything else (the order, the stages, the other
orders). Each attempt is in the journal of the dialog («Чаты → Бот») and in «Уведомления клиенту» of the order.

«Отменён» (the scenario 2026-12-25): when «Клиенту в бот: заказ отменён» is switched on (off by default), an order of the bot that came
to «Отмена» after the switch-on is told once (cancel_told); taken back into work and cancelled again — told again. One try: a message the
messenger did not take is noted as not delivered."""
from __future__ import annotations

import logging
from typing import Callable, Dict, Optional

from . import bot

log = logging.getLogger(__name__)

RANK = {"placed": 1, "moving": 1, "at_point": 2, "done": 3, "shipped": 3}     # the stage's role → the step told
SILENT = {"shipped"}            # «Отправлен в ТК»: the end of the order, but «выдан» does not fit it — nothing is sent, the step is passed
CLOSED = ("cancel", "oth", "return_agree", "return_given", "return")         # the order left the way to the buyer: its pass is over
# the owner 2026-12-10: an order of the bot taken back into work from «Отмена» / «На ОТХ» is a new pass — its steps are told again,
# each once a pass (told goes back to 0 while it stands on such a stage: rank 0 there, so it takes no place of the others)
STATUS = {1: "processing", 2: "ready", 3: "done"}                  # the step → the buyer's status (site_api.BUYER_STATUS) of the notice
TRIES = 3
BATCH = 50
KEEP_DAYS = 60                                                     # older orders are not told any more (a stage set long after)
_RANK_SQL = "CASE s.code %s ELSE 0 END" % " ".join("WHEN '%s' THEN %d" % (k, v) for k, v in RANK.items())


def _key(rank: int) -> str:
    from . import message_texts
    return {1: message_texts.BOT_PLACED, 2: message_texts.BOT_ARRIVED, 3: message_texts.BOT_DONE}[rank]


def clean(text: str) -> str:
    """A line whose value is empty («Адрес: , » of an order without a point) is left out."""
    out = []
    for line in str(text or "").split("\n"):
        line = line.rstrip(" ,")
        head, sep, value = line.partition(":")
        if sep and not value.strip(" ,.;—-") and head.strip():
            continue
        out.append(line)
    return "\n".join(out).strip()


def text_of(conn, order_id: int, rank: int, now: str) -> str:
    from . import message_texts, order_templates, orders
    values = order_templates.values(conn, orders.get_card(conn, order_id), now)
    return clean(message_texts.text(conn, _key(rank), **values))


def tick(conn, now: str, sender_for: Callable[[str], Optional[bot.Sender]]) -> Dict[str, int]:
    """{"sent", "failed", "skipped"} of this pass. Only the orders whose stage is further than the step told are read (an order that stays
    on a stage takes no place of the others); a step is taken (told = the step, compare-and-set) before it is sent, so two passes at once
    never send it twice; a failure gives the step back with one try more (TRIES in all, any failure)."""
    from datetime import datetime, timedelta
    from . import message_texts, order_arrive, site_api
    done = {"sent": 0, "failed": 0, "skipped": 0}
    since = (datetime.fromisoformat(now[:19]) - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    conn.execute("UPDATE bot_order SET told = 0, tries = 0 WHERE order_id > 0 AND told > 0 AND order_id IN (SELECT c.id FROM order_card c "
                 "JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (%s))" % ",".join("'%s'" % c for c in CLOSED))
    conn.commit()
    _cancelled(conn, now, since, sender_for, done)
    rows = conn.execute(
        "SELECT b.token, b.order_id, b.told, b.tries, s.code, d.id, d.transport, d.chat_id, %s FROM bot_order b "
        "JOIN order_card c ON c.id = b.order_id JOIN order_stage s ON s.id = c.stage_id JOIN bot_dialog d ON d.id = b.dialog_id "
        "WHERE b.order_id > 0 AND b.told < 3 AND b.created_at >= ? AND %s > b.told ORDER BY b.created_at LIMIT ?" % (_RANK_SQL, _RANK_SQL),
        (since, BATCH * 4)).fetchall()
    senders: Dict[str, Optional[bot.Sender]] = {}
    handled = 0
    for token, order_id, told, tries, code, dialog_id, transport, chat_id, rank in rows:
        told, tries, rank = int(told or 0), int(tries or 0), int(rank or 0)
        if handled >= BATCH:
            break
        if rank >= 2:                                              # «Получил частично»: the step of the whole order, told when the rest comes
            rank = RANK.get(order_arrive.shown_stage(conn, order_id, code)[0], rank)
            if rank <= told:
                continue
        if code in SILENT or not message_texts.enabled(conn, _key(rank)):
            conn.execute("UPDATE bot_order SET told = ?, tries = 0 WHERE token = ? AND told = ?", (rank, token, told))
            conn.commit()
            done["skipped"] += 1
            continue
        if transport not in senders:
            senders[transport] = sender_for(transport)
        send = senders[transport]
        if send is None:                                           # the bot of that messenger is off: waits (the order is not lost)
            continue
        if conn.execute("UPDATE bot_order SET told = ? WHERE token = ? AND told = ?", (rank, token, told)).rowcount != 1:
            conn.rollback()                                        # another pass took it
            continue
        conn.commit()
        handled += 1
        sent = 0
        try:
            out = ahead(conn, {"text": text_of(conn, order_id, rank, now), "order_id": order_id}, rank, dialog_id)
            sent = bot.deliver(conn, {"id": dialog_id, "chat_id": chat_id, "transport": transport}, [out], send, now)
            if sent and out.get("tip"):                            # the advice after the issue: once a dialog
                conn.execute("INSERT OR IGNORE INTO bot_tip (dialog_id, order_id, at) VALUES (?,?,?)", (dialog_id, order_id, now))
                conn.commit()
        except Exception:                                          # one order never stops the others
            conn.rollback()
            log.exception("the bot's notice of order %s failed", order_id)
        try:
            if sent or tries + 1 >= TRIES:
                conn.execute("UPDATE bot_order SET tries = 0 WHERE token = ?", (token,))
                site_api.add_notices(conn, order_id, [{"channel": transport, "status": STATUS[rank], "delivered": bool(sent), "at": now}], now,
                                     source="bot", author="bot")
            else:                                                  # given back: tried again on the next pass
                conn.execute("UPDATE bot_order SET told = ?, tries = tries + 1 WHERE token = ? AND told = ?", (told, token, rank))
            conn.commit()
        except Exception:
            conn.rollback()
            log.exception("the bot's notice of order %s was not noted", order_id)
        done["sent" if sent else "failed"] += 1
    return done


def ahead(conn, out: dict, rank: int, dialog_id: int) -> dict:
    """«На шаг впереди» (bot_setup «ahead», off by default): «на точке» — when to come, mounting, «Маршрут» to the order's point; «выдан» — once
    a dialog the advice on the bolts and the pressure (out["tip"]: noted when delivered)."""
    from . import bot_order, bot_setup
    if not bot_setup.on(conn, "ahead"):
        return out
    if rank == 2:
        out["text"] = (out["text"] + "\n" + bot_setup.text(conn, "ready_tail")).strip()
        row = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (out["order_id"],)).fetchone()
        point = bot_order._point(conn, int(row[0])) if row and str(row[0] or "").isdigit() else None
        url = bot_order.route_url(point)
        if url:
            out["buttons"] = [[("Маршрут", url)]]
    if rank == 3 and conn.execute("SELECT 1 FROM bot_tip WHERE dialog_id = ?", (dialog_id,)).fetchone() is None:
        out["text"] = (out["text"] + "\n\n" + bot_setup.text(conn, "done_tip")).strip()
        out["tip"] = True
    return out


def _cancelled(conn, now: str, since: str, sender_for, done: Dict[str, int]) -> None:
    """The buyers of the orders cancelled since the text was switched on are told once (compare-and-set on cancel_told)."""
    from . import message_texts, order_templates, orders, site_api, store
    conn.execute("UPDATE bot_order SET cancel_told = 0 WHERE cancel_told != 0 AND order_id IN (SELECT c.id FROM order_card c "
                 "JOIN order_stage s ON s.id = c.stage_id WHERE s.code != 'cancel')")
    conn.commit()
    key = message_texts.BOT_CANCELLED
    if not message_texts.enabled(conn, key):
        return
    on_at = store.get_state(conn, message_texts.ON_AT_KEY % key) or ""
    rows = conn.execute(
        "SELECT b.token, b.order_id, d.id, d.transport, d.chat_id FROM bot_order b JOIN order_card c ON c.id = b.order_id "
        "JOIN order_stage s ON s.id = c.stage_id JOIN bot_dialog d ON d.id = b.dialog_id WHERE b.order_id > 0 AND b.cancel_told = 0 "
        "AND s.code = 'cancel' AND b.created_at >= ? AND c.entered_at >= ? ORDER BY b.created_at LIMIT ?", (since, on_at, BATCH)).fetchall()
    senders_: Dict[str, Optional[bot.Sender]] = {}
    for token, order_id, dialog_id, transport, chat_id in rows:
        if transport not in senders_:
            senders_[transport] = sender_for(transport)
        send = senders_[transport]
        if send is None:
            continue
        if conn.execute("UPDATE bot_order SET cancel_told = 1 WHERE token = ? AND cancel_told = 0", (token,)).rowcount != 1:
            conn.rollback()
            continue
        conn.commit()
        sent = 0
        try:
            values = order_templates.values(conn, orders.get_card(conn, order_id), now)
            text = clean(message_texts.text(conn, key, **values))
            sent = bot.deliver(conn, {"id": dialog_id, "chat_id": chat_id, "transport": transport}, [{"text": text, "order_id": order_id}], send, now)
            site_api.add_notices(conn, order_id, [{"channel": transport, "status": "cancelled", "delivered": bool(sent), "at": now}], now,
                                 source="bot", author="bot")
            conn.commit()
        except Exception:                                          # one order never stops the others
            conn.rollback()
            log.exception("the bot's notice of the cancel of order %s failed", order_id)
        done["sent" if sent else "failed"] += 1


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

