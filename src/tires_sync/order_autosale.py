"""The sale of an order written by itself (the owner 2026-12-01): an order that enters a stage of the role «Выполнено» or «Отправлен в ТК»
gets its sale in «Продажи» on the day it entered — the very record of «Записать продажу» (orders.record_sales: one sale per position, the
money fixed in the order, once only), never another formula.

- Once per stay: the stay (the order and the moment it entered the stage) is marked in app_state whatever came of it. A sale reversed by
  hand on «Выполнено» is never written again for the same stay; leaving the stage and coming back is a new stay.
- A sale written already (the button, the rule «записать продажу», the sale of the tyres from «На ОТХ» of the point: oth_point_sale,
  whose order B is sold through the same record) is never written twice: record_sales refuses, the stay is only marked.
- No price of the sale or no purchase (or no positions): nothing is written, a task to the order's responsible of the office says why.
- A day of a closed period of «Раздел прибыли» (finance_period) is not written: the closed count stays as it was closed.
- Only the stays from START: the orders done before it are as they were (no sale written for them).
- `sweep` (orders-tick, every pass, and «orders-autosale» by hand): the stays from START no move marked (entered before this version,
  or a way of the stage that is not orders.move_card) — the same record at the day of the stay. Leaving the stage reverses the sale
  (orders.move_card: the reversal of «Отменить продажу», reversed_at)."""
from __future__ import annotations

import logging
from typing import List, Optional

from . import orders

log = logging.getLogger("tires_sync.orders")

START = "2026-11-27"                    # the owner 2026-12-15: the money is counted from 27.11 (included): the orders done 27–30.11 get
                                        # their sale too (sweep, on the day of the stay); earlier orders are not touched. The points are
                                        # not paid anew for those days (order_report.late_unpaid): their account is closed up to 30.11
ROLES = ("done", "shipped")             # «Выполнено», «Отправлен в ТК»
KEY = "auto_sale:%d:%s"                 # the stay of an order on such a stage: its moment of entering
AUTHOR = "система"
DONE_LINE = "Продажа записана автоматически: заказ на этапе «%s» с %s."
CLOSED_LINE = "Продажа не записана автоматически: %s входит в закрытый период «Раздела прибыли». Запишите её вручную, если нужно."
TASK_TITLE = "Продажа не записана: заказ №%s"
TASK_NOTE = ("Заказ на этапе «%s» с %s, но продажа не записалась сама: %s Исправьте в карточке и нажмите «Записать продажу» "
             "(«Продажа и расчёты»).")


def role_of(stage: dict) -> str:
    """The role of a stage (PR «Роль этапа»: stage["role"], empty for an own stage); before it, the stage's code (always equal then)."""
    if "role" in stage:
        return str(stage.get("role") or "")
    return str(stage.get("code") or "")


def sells(stage: dict) -> bool:
    return role_of(stage) in ROLES


def _day(card: dict) -> str:
    return str(card.get("entered_at") or "")[:10]


def closed(conn, day: str) -> bool:
    try:
        return conn.execute("SELECT 1 FROM finance_period WHERE start_day <= ? AND end_day >= ? LIMIT 1", (day, day)).fetchone() is not None
    except Exception:                                                 # noqa: BLE001 - a base without «Раздел прибыли»: nothing is closed
        return False


def _marked(conn, card: dict) -> bool:
    return conn.execute("SELECT 1 FROM app_state WHERE key = ?", (KEY % (card["id"], card["entered_at"]),)).fetchone() is not None


def _mark(conn, card: dict, value: str) -> None:
    conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (KEY % (card["id"], card["entered_at"]), value))
    conn.commit()


def plan(conn, card: dict) -> dict:
    """What the record would do for the card as it stands: {"order", "day", "pieces", "sum", "write" (bool), "why" (no write: the reason)}.
    Reading only."""
    sold = [it for it in card["items"] if int(it["qty"]) >= 1]
    out = {"order": card["id"], "label": card.get("webmim_number") or str(card["id"]), "day": _day(card),
           "pieces": sum(int(it["qty"]) for it in sold), "sum": round(sum(float(it["sale_unit"]) * int(it["qty"]) for it in sold), 2),
           "write": False, "why": ""}
    if card["sale_ids"]:
        out["why"] = "продажа уже записана"
    elif card["stage"].get("kind") != "won":
        out["why"] = "этап «%s» не успешный" % card["stage"]["name"]
    elif not sold:
        out["why"] = "в заказе нет позиций"
    elif any(float(it["sale_unit"]) <= 0 for it in sold):
        out["why"] = "не указана цена продажи"
    elif any(not float(it["supplier_price"]) > 0 for it in sold):
        out["why"] = "не указана закупка"
    elif closed(conn, out["day"]):
        out["why"] = "день в закрытом периоде"
    else:
        out["write"] = True
    return out


def on_enter(conn, card_id, now: str, author: str = AUTHOR) -> Optional[str]:
    """The card entered a stage just now (orders.move_card after its commit, oth_point_sale): its sale, if the stage sells. Never raises:
    the move stands whatever happens to the sale. Returns what was done ("sold", "task", "had", "closed", "left", None: nothing to do)."""
    try:
        card = orders.get_card(conn, card_id)
        if not sells(card["stage"]) or _day(card) < START:
            return None
        return _stay(conn, card, now, author)
    except Exception:                                                 # noqa: BLE001 - the move is made: a sale left unwritten waits for sweep
        conn.rollback()
        log.exception("the automatic sale of order %s", card_id)
        return None


def _stay(conn, card: dict, now: str, author: str) -> Optional[str]:
    """The stay's sale. The stay is marked once it is decided (a failure of another kind leaves it to the next sweep); two workers at
    once: record_sales writes one sale only (its claim), the other one reads «уже»."""
    if _marked(conn, card):                                           # this stay was taken care of (the move, an earlier sweep)
        return None
    done = _decide(conn, card, now, author)
    _mark(conn, card, done)
    return done


def _decide(conn, card: dict, now: str, author: str) -> str:
    if card["sale_ids"]:
        return "had"
    day = _day(card)
    if closed(conn, day):
        orders.add_event(conn, card["id"], now, AUTHOR, "sale", CLOSED_LINE % _shown(day))
        conn.commit()
        return "closed"
    try:
        orders.record_sales(conn, card["id"], day, now, author, now[:10])
    except orders.OrderError as err:
        conn.rollback()
        text = str(err)
        now_card = orders.get_card(conn, card["id"])
        if "уже" in text or now_card["sale_ids"]:                     # written meanwhile by a person or a rule: never twice
            return "had"
        if now_card["stage_id"] != card["stage_id"] or now_card["entered_at"] != card["entered_at"]:
            return "left"                                             # moved on meanwhile: no task for a stage it is not on
        _task(conn, card, text, now)
        return "task"
    orders.add_event(conn, card["id"], now, AUTHOR, "sale", DONE_LINE % (card["stage"]["name"], _shown(day)))
    conn.commit()
    return "sold"


def _shown(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(day) >= 10 else day


def _task(conn, card: dict, why: str, now: str) -> None:
    """One task to the order's responsible of the office (else the owner's login), due now."""
    from . import order_manager, order_notify, order_oth, tasks
    try:
        owner = order_notify.get_owner_login(conn)
        tasks.add(conn, kind="other", title=(TASK_TITLE % order_manager.label(card))[:tasks.TITLE_MAX], due_at=now[:16], now=now,
                  author=AUTHOR, owner_login=owner, note=TASK_NOTE % (card["stage"]["name"], _shown(_day(card)), why),
                  assignee=order_oth.office_assignee(conn, card["id"]), order_id=card["id"], commit=False)
        conn.commit()
    except Exception:                                                 # noqa: BLE001 - the journal says it at least
        conn.rollback()
        log.exception("the task of the unwritten sale of order %s", card["id"])
        orders.add_event(conn, card["id"], now, AUTHOR, "sale", "Продажа не записана автоматически: %s" % why, level="yellow")
        conn.commit()


def pending(conn) -> List[int]:
    """The orders on a selling stage since START, no sale, the stay not marked (the move of this version marks it)."""
    out = []
    for card_id, entered in conn.execute("SELECT c.id, c.entered_at FROM order_card c WHERE c.entered_at >= ? AND c.sale_ids = '[]' "
                                         "AND c.stage_id IN (SELECT id FROM order_stage WHERE kind = 'won') ORDER BY c.entered_at, c.id",
                                         (START,)).fetchall():
        if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (KEY % (card_id, entered),)).fetchone() is None:
            out.append(int(card_id))
    return out


def sweep(conn, now: str, apply: bool = True) -> List[dict]:
    """The stays from START left unmarked: their sale at the day of the stay (`apply`), or only what would be done (no write at all).
    Idempotent: a stay is taken once. [plan + "done" (on_enter's result, apply only)]."""
    out = []
    for card_id in pending(conn):
        try:
            card = orders.get_card(conn, card_id)
            if not sells(card["stage"]):
                continue
            found = plan(conn, card)
            if apply:
                found["done"] = _stay(conn, card, now, AUTHOR)
            out.append(found)
        except Exception:                                             # noqa: BLE001 - one order never stops the others
            conn.rollback()
            log.exception("the automatic sale of order %s (sweep)", card_id)
    return out
