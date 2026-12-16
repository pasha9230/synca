"""«Вернуть клиенту» by itself (the owner 2026-12-16: «уменьши ручной труд и человеческий фактор»): an order whose client paid (a transfer on
a card — the payment at «Выполнено», more rarely a prepayment) went to «Отмена», was deleted, went to «На ОТХ», «Согласование возврата»,
«На возврат», «Вернули поставщику», or its sale was reversed — and what may be given back (money_refund.open_sums) is above 0: ONE task
«Вернуть клиенту N ₽» to the order's responsible of the office (else the owner) with the link to «Вернули клиенту», and a row of that
person's bell. One per order (app_state KEY → the task); its sum follows what is left. Closed by itself («система», done) once nothing is
left: given back in full, the order back in work, sold again (the money counted in the sale).

Nothing here moves money: the person gives it back and presses «Вернули клиенту». Called after the moves of an order, its deletion and
restore, «Вернули клиенту» / «Отменить» (for that order) and by the hourly orders-tick (every order). Never raises into the caller."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Dict, Iterable, Optional

KEY = "refund_task:%d"                  # app_state: the open task of the order (as money_refund stores it: the one its transfers count with)
TITLE = "Вернуть клиенту"
AUTHOR = "система"
DUE_HOURS = 4
CENT = 0.005
log = logging.getLogger("tires_sync.orders")


def _money(value: float) -> str:
    from .finance import _money as fmt
    return fmt(value)


def due(conn, main_login: str, targets: Optional[Iterable[int]] = None) -> Dict[int, dict]:
    """Order → {"amount" (what is left to give back), "why", "who": [(label, amount, way)]}: from money_refund.open_sums."""
    from . import money_refund, order_prepay
    if targets is None:
        items = money_refund.open_sums(conn, main_login)
    else:
        items = [x for t in sorted(set(targets)) for x in money_refund.open_sums(conn, main_login, order_id=t)]
    prepaid = {(r[0], r[1]) for r in conn.execute("SELECT order_id, receiver FROM finance_card_receipt WHERE deleted_at = '' AND comment = ?",
                                                  (order_prepay.RECEIPT_COMMENT,))}
    out: Dict[int, dict] = {}
    for x in items:
        got = out.setdefault(x["order_id"], {"amount": 0.0, "left": x["left"], "why": x["why"], "who": []})
        got["amount"] = round(min(got["left"], got["amount"] + x["available"]), 2)
        way = "предоплата переводом на карту" if (x["order_id"], x["receiver"]) in prepaid else "перевод на карту"
        got["who"].append((x["label"], x["available"], way))
    return {k: v for k, v in out.items() if v["amount"] >= CENT}


def _task(conn, task_id) -> Optional[dict]:
    if not task_id:
        return None
    row = conn.execute("SELECT id, title, note FROM callback_task WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL", (task_id,)).fetchone()
    return {"id": row[0], "title": row[1], "note": row[2]} if row else None


def open_task(conn, order_id: int) -> Optional[dict]:
    """The open task «Вернуть клиенту» of the order: by our key, else one of the system on the order (a deleted order restored brings its
    own back)."""
    from . import store
    raw = store.get_state(conn, KEY % int(order_id))
    found = _task(conn, int(raw)) if raw and str(raw).isdigit() else None
    if found:
        return found
    row = conn.execute("SELECT id FROM callback_task WHERE order_id = ? AND created_by = ? AND title LIKE ? AND done_at IS NULL "
                       "AND cancelled_at IS NULL ORDER BY id LIMIT 1", (int(order_id), AUTHOR, TITLE + " %")).fetchone()
    return _task(conn, row[0]) if row else None


def _texts(conn, order_id: int, item: dict):
    card = conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (order_id,)).fetchone()
    label = str((card[0] if card else "") or order_id)
    title = "%s %s — заказ №%s%s" % (TITLE, _money(item["amount"]), label, "" if card else " (удалён)")
    who = "; ".join("принял(а) %s — %s, %s" % (name, _money(amount), way) for name, amount, way in item["who"])
    note = ("Клиент платил по заказу №%s, %s: %s. Не возвращено: %s. Когда вернёте деньги клиенту, нажмите «Вернули клиенту»: "
            "/finance/money/refund?order=%d" % (label, item["why"], who, _money(item["amount"]), order_id))
    return title, note, card is not None


def _close(conn, task_id: int, now: str, why: str) -> None:
    conn.execute("UPDATE callback_task SET done_at = ?, done_by = ? WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL", (now, AUTHOR, task_id))
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (now, AUTHOR, "callback_done", '{"task": %d, "result": "%s"}' % (task_id, why)))


def _targets(conn, order_ids: Iterable[int]) -> set:
    """The orders the transfers of these count with; only those with a transfer on a card or an open task of ours (else nothing to do)."""
    from . import finance_dds
    sources = finance_dds._sources(conn)
    out = set()
    for oid in order_ids:
        target = sources.get(int(oid), int(oid))
        ids = [o for o, t in sources.items() if t == target] + [target]
        if conn.execute("SELECT 1 FROM finance_card_receipt WHERE deleted_at = '' AND order_id IN (%s) LIMIT 1" % ",".join("?" * len(ids)),
                        ids).fetchone() or open_task(conn, target):
            out.add(target)
        if target != int(oid) and open_task(conn, int(oid)):        # merged since: its task closes, the merged order gets one
            out.add(int(oid))
    return out


def sync(conn, now: str, order_ids: Optional[Iterable[int]] = None, main_login: Optional[str] = None) -> dict:
    """Set, follow and close the tasks: of these orders (None: every order). {"made", "closed", "changed"}. Commits."""
    from . import critical, order_notify, order_oth, store, tasks
    main_login = main_login or order_notify.written_owner_login(conn)
    if order_ids is not None:
        targets = _targets(conn, order_ids)
        if not targets:
            return {"made": 0, "closed": 0, "changed": 0}
        wanted = due(conn, main_login, targets)
        known = set(targets)
    else:
        wanted = due(conn, main_login)
        known = {int(k.split(":")[1]) for (k,) in conn.execute("SELECT key FROM app_state WHERE key LIKE 'refund_task:%'")}
        known |= {int(r[0]) for r in conn.execute("SELECT order_id FROM callback_task WHERE created_by = ? AND title LIKE ? AND order_id IS NOT NULL "
                                                  "AND done_at IS NULL AND cancelled_at IS NULL", (AUTHOR, TITLE + " %"))}
        known |= set(wanted)
    made = closed = changed = 0
    for oid in sorted(known):
        found = open_task(conn, oid)
        item = wanted.get(oid)
        if item is None:
            if found:
                _close(conn, found["id"], now, "деньги клиенту вернули или снова засчитаны в продажу")
                closed += 1
            conn.execute("DELETE FROM app_state WHERE key = ?", (KEY % oid,))
            continue
        title, note, exists = _texts(conn, oid, item)
        if found:
            if exists:                                                    # a deleted order restored: the task is its again, a second one goes
                conn.execute("UPDATE callback_task SET order_id = ? WHERE id = ? AND order_id IS NULL", (oid, found["id"]))
                for (other,) in conn.execute("SELECT id FROM callback_task WHERE order_id = ? AND created_by = ? AND title LIKE ? AND id != ? "
                                             "AND done_at IS NULL AND cancelled_at IS NULL", (oid, AUTHOR, TITLE + " %", found["id"])).fetchall():
                    _close(conn, other, now, "повтор задачи")
            if (found["title"], found["note"]) != (title, note):
                conn.execute("UPDATE callback_task SET title = ?, note = ? WHERE id = ?", (title, note, found["id"]))
                changed += 1
            conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (KEY % oid, str(found["id"])))
            continue
        owner = order_notify.get_owner_login(conn)
        whom = order_oth.office_assignee(conn, oid) if exists else owner
        stamp = (datetime.fromisoformat(now[:16]) + timedelta(hours=DUE_HOURS)).strftime("%Y-%m-%dT%H:%M")
        task_id = tasks.add(conn, kind="other", title=title, due_at=stamp, note=note, now=now, author=AUTHOR, owner_login=owner,
                            assignee=whom, order_id=oid if exists else None, commit=False, journal=False)
        conn.execute("UPDATE callback_task SET note = ? WHERE id = ?", (note, task_id))      # the whole text (tasks cuts to its length)
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (KEY % oid, str(task_id)))
        if exists:
            from . import orders
            orders.add_event(conn, oid, now, AUTHOR, "field", "Задача: %s" % title)
        made += 1
        if not critical.note(conn, [whom], "%s. %s" % (title, note), now):        # the bell of the assignee (its audit commits all)
            conn.commit()
    conn.commit()
    return {"made": made, "closed": closed, "changed": changed}


def after(conn, order_ids: Iterable[int], now: str, main_login: Optional[str] = None) -> None:
    """For the hooks (a move, a deletion, a refund): sync of these orders; a failure is only logged, never the caller's."""
    try:
        sync(conn, now, [int(x) for x in order_ids if x], main_login)
    except Exception:                                                     # noqa: BLE001 - the hourly tick tries again
        try:
            conn.rollback()
        except Exception:                                                 # noqa: BLE001
            pass
        log.exception("the task «Вернуть клиенту» of orders %s", list(order_ids))
