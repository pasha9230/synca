"""An alert that needs a person's action also sets a task (the owner 2026-12-04: «Задачи формировать в разделе «Задачи» — это то, что нужно
сделать. А уведомления — в разделе «Уведомлений»»). The alert stays as it is (the bell, «Уведомления», the journal: nothing changes there);
here only the task of «Задачи» beside it.

Which alerts (SPECS, by the title alert_view.describe gives the record): only those whose «что сделать» is a person's work and that no task of
the system covers already (the table in the PR). Several alerts of one meaning share a group («узнайте у точки», «свяжитесь с клиентом»):
one open task per order and group (app_state KEY → the task's id), never a second while it is open. A task of the same meaning set by
another part of the system (COVERED: «Позвонить…», «Возврат поставщику») is enough: none of ours then.

To whom: as the alert (order_alerts._mine): the order's responsible of the office, else the owner's login (order_oth.office_assignee); an
order of a point's own Avito account is no alert of the office (order_alerts._quiet): no task. The due: now + the minutes of the spec.

Closed by itself («система», done) only when the alert is taken off by its cause today: a red record resolved for everybody
(order_alerts.resolve: the stage moved, the position added, the message sent…) when no other open red record of the group stays, or a
record that ends it (CLOSERS: the handed-over client taken or the handoff cancelled). «Разобрался» of one person, «Принять все» and the
yellow records seen are no cause gone: the task stays for its assignee to close.

Nothing here writes to a client, a point, VK, Telegram, Avito or WebMIM; no table is added (app_state only). A failure never stops the
record of the journal (a savepoint, logged)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

KEY = "alert_task:%d:%s"                       # app_state: the open task of an order and a group
AUTHOR = "система"
WEBMIM_CHECK = "WebMIM: нужно сверить"
NOTE_MAX = 1000                                # the system's own text (order_call.NOTE_MAX)
log = logging.getLogger("tires_sync.orders")

# alert_view title -> (group, kind of «Задачи», minutes to the due, the kinds of record it is set for (None: any), only when the system wrote it)
SPECS = {
    "Нет номера заказа WebMIM": ("webmim-number", "other", 240, None, False),
    "Точку не удалось спросить о заказе": ("ask-point", "other", 120, None, False),
    "Точка не ответила, забрал ли клиент заказ": ("ask-point", "other", 120, None, False),
    "Вопрос точке мог не дойти": ("ask-point", "other", 120, None, False),
    "Позвоните клиенту": ("call-client", "callback", 120, None, False),
    "Не видно ответа клиента о резерве": ("call-client", "callback", 120, None, False),
    "Клиент не пришёл за заказом": ("call-client", "callback", 120, None, False),
    "Напоминание о резерве не отправлено": ("reply-client", "other", 120, None, False),
    "Резерв не продлён автоматически": ("extend-reserve", "other", 120, None, False),
    "Заказ не переведён на ОТХ": ("move-oth", "other", 120, None, False),
    "7-й день на ОТХ: заказ не переведён на возврат": ("return-move", "return", 240, None, False),
    "Задача возврата не поставлена": ("return-move", "return", 240, None, False),
    "Точка вернула шины поставщику": ("return-amount", "other", 240, None, False),
    "Отказ клиента: заказ не переведён": ("move-refused", "other", 120, None, False),
    "Точка передала клиента": ("handoff", "order", 15, None, False),
    "Клиента с точки не взяли в работу вовремя": ("handoff", "order", 15, None, False),
    "Проверьте телефон клиента": ("check-phone", "other", 60, None, False),
    "Похоже, этот клиент уже есть в заказах": ("check-double", "other", 120, None, False),
    "Точка не открыла оповещение": ("call-point", "other", 30, None, False),
    "Клиенту не сообщили, что шины на точке": ("tell-arrived", "callback", 120, None, False),
    "Автодействие не выполнено": ("rule-failed", "other", 120, ("rule",), False),
    "Этап заказа не сменён": ("refused", "other", 60, None, True),
    "Позиция не отправлена клиенту": ("position", "other", 60, None, False),
    "Фото не отправлено клиенту": ("photo", "other", 60, None, False),
    "Сообщение клиенту не отправлено": ("message", "other", 60, ("chat",), False),     # «autosend»: order_autosend sets its own task
    "Сообщение точке не отправлено": ("message-point", "other", 60, ("chat",), False),
    "Шины с ОТХ взяты не полностью": ("oth-partial", "other", 60, None, False),
    "Шины не вернулись в продажу": ("oth-back", "other", 120, None, False),
    WEBMIM_CHECK: ("webmim-check", "other", 240, None, True),        # a person's «Создать в WebMIM» sees its answer
}
CALLS = ("call-client", "tell-arrived")
# a task of the system of the same meaning, open on the order: ours is not set (the owner: «не плодить задачи на одно и то же»)
COVERED = {"call-client": ("callback", "Позвонить"), "tell-arrived": ("callback", "Позвонить"), "return-move": ("return", "")}
# records that end the cause of a group's task: (kind, the start of the text) -> group
# (review: a move of the stage is «взяли» by itself, order_manager.take: the order left «Передано с точки»)
CLOSERS = (("handoff", "Клиент взят в работу", "handoff"), ("handoff", None, "handoff"), ("stage", "", "handoff"))
UNCLEAR = "ответил на напоминание о сроке резерва неясно"   # order_reserve._clarify: «Сообщение клиенту … не отправлено», not the date
PER_POINT = ("call-point",)                    # one cause for every order of the point (it opens no alert): one task per point


def names_purchase(task: dict) -> bool:
    """The panel's own task of the group «webmim-check»: its note may name MIM's sum and our purchase (webmim_cabinet.SUM_DIFFERS)."""
    return task.get("created_by") == AUTHOR and WEBMIM_CHECK in str(task.get("title") or "")


def _closer(kind: str, text: str) -> Optional[str]:
    from .order_manager import CANCELLED_MARK
    for of_kind, start, group in CLOSERS:
        if kind != of_kind:
            continue
        if (start is not None and text.startswith(start)) or (start is None and CANCELLED_MARK in text):
            return group
    return None


def spec_of(kind: str, text: str, level: str, at: str = "") -> Optional[tuple]:
    """(title, action, focus, spec) of a record that sets a task; None for any other (a grey or green one, no spec, another kind)."""
    if level not in ("red", "yellow"):
        return None
    from . import alert_view
    shown = alert_view.describe({"kind": kind, "text": text, "level": level, "at": at})
    spec = SPECS.get(shown["title"])
    if spec is None or (spec[3] is not None and kind not in spec[3]):
        return None
    if UNCLEAR in text:                                           # the client's unclear answer: the message to them failed
        if level != "red":                                        # a 402 the sync sends again: it may still go by itself
            return None
        return "Сообщение клиенту не отправлено", "Напишите клиенту вручную.", "", SPECS["Напоминание о резерве не отправлено"]
    return shown["title"], shown["action"], shown["focus"], spec


def _open_task(conn, task_id, order_id) -> bool:
    """Open and still of this order (order_merge moves the tasks to the merged order: the old key is then stale)."""
    return bool(task_id) and conn.execute("SELECT 1 FROM callback_task WHERE id = ? AND order_id = ? AND done_at IS NULL AND cancelled_at IS NULL",
                                          (task_id, order_id)).fetchone() is not None


def task_of(conn, order_id: int, group: str) -> Optional[int]:
    """The open task of the order and the group, or None."""
    from . import store
    raw = store.get_state(conn, KEY % (order_id, group))
    task_id = int(raw) if raw and raw.isdigit() else None
    return task_id if _open_task(conn, task_id, order_id) else None


def _covered(conn, order_id: int, group: str) -> bool:
    if group in PER_POINT:                                        # an open task of the group on another order of the same point
        point = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (order_id,)).fetchone()
        for (raw,) in conn.execute("SELECT a.value FROM app_state a WHERE a.key LIKE ?", ("alert_task:%%:%s" % group,)).fetchall():
            row = conn.execute("SELECT c.point_id FROM callback_task t JOIN order_card c ON c.id = t.order_id WHERE t.id = ? "
                               "AND t.done_at IS NULL AND t.cancelled_at IS NULL", (int(raw) if str(raw).isdigit() else 0,)).fetchone()
            if row and point and point[0] is not None and row[0] == point[0]:
                return True
        return False
    kind, word = COVERED.get(group, (None, None))
    if kind is None:
        return False
    for task_kind, title in conn.execute("SELECT kind, title FROM callback_task WHERE order_id = ? AND done_at IS NULL AND cancelled_at IS NULL",
                                         (order_id,)):
        if task_kind == kind or (word and word in (title or "")):
            return True
    return False


def _human(conn, author: str) -> bool:
    """A panel person wrote it (they did it and saw the answer): not the system."""
    from . import order_alerts
    return str(author or "") in order_alerts.people_kinds(conn)


def on_event(conn, order_id, event_id: int, now: str, author: str, kind: str, text: str, level: str) -> Optional[int]:
    """orders.add_event: the record just written sets its task (SPECS) or closes one (CLOSERS). The id of a task set, else None. Never raises:
    in a savepoint of the caller's transaction, nothing of the caller is lost or saved here."""
    if not order_id:
        return None
    closes = _closer(kind, str(text or ""))
    found = None if closes else spec_of(kind, str(text or ""), level, now)
    if not closes and found is None:
        return None
    conn.execute("SAVEPOINT alert_task")
    try:
        if closes:
            close_group(conn, order_id, closes, now, "клиент взят в работу" if "взят" in text or kind == "stage" else "передача отменена")
            made = None
        else:
            made = _set(conn, order_id, event_id, now, author, kind, str(text or ""), found)
        conn.execute("RELEASE SAVEPOINT alert_task")
        return made
    except Exception:                                                    # noqa: BLE001 - the alert is there all the same
        conn.execute("ROLLBACK TO SAVEPOINT alert_task")
        conn.execute("RELEASE SAVEPOINT alert_task")
        log.exception("the task of the alert %s of order %s", event_id, order_id)
        return None


def _set(conn, order_id: int, event_id: int, now: str, author: str, kind: str, text: str, found: tuple) -> Optional[int]:
    from . import alert_view, order_manager, order_notify, order_oth, order_points, orders, store, tasks
    title, action, _focus, (group, task_kind, minutes, _kinds, system_only) = found
    if system_only and _human(conn, author):
        return None
    if task_of(conn, order_id, group) or _covered(conn, order_id, group):
        return None
    if order_points.of_account(conn, order_id) is not None:            # the point's own order: no alert of the office, no task
        return None
    card = orders.get_card(conn, order_id)
    due = (datetime.fromisoformat(now[:16]) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")
    note = "%s %s" % (action, alert_view.clean(text, alert_view.people_names(conn), kind))
    task_id = tasks.add(conn, kind=task_kind, title="%s — заказ №%s" % (title, order_manager.label(card)), due_at=due, note=note, now=now,
                        author=AUTHOR, owner_login=order_notify.get_owner_login(conn), assignee=order_oth.office_assignee(conn, order_id),
                        order_id=order_id, commit=False, journal=False)     # the alert is the order's record already
    conn.execute("UPDATE callback_task SET note = ? WHERE id = ?", (" ".join(note.split())[:NOTE_MAX], task_id))   # the whole text
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (KEY % (order_id, group), str(task_id)))
    return task_id


def close_group(conn, order_id: int, group: str, now: str, why: str) -> bool:
    """The cause is gone: the open task of the group closes as done by «система» (the audit; no line in the order's journal, as when set), in the caller's
    transaction (nothing is committed). True when one was closed."""
    task_id = task_of(conn, order_id, group)
    if task_id is None:
        return False
    conn.execute("UPDATE callback_task SET done_at = ?, done_by = ? WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL", (now, AUTHOR, task_id))
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                 (now, AUTHOR, "callback_done", '{"task": %d, "result": "%s"}' % (task_id, why.replace('"', "'"))))
    return True


def on_resolved(conn, event: dict, now: str) -> None:
    """order_alerts.resolve: a red record closed for everybody by its cause. Its group's task closes when no other red record of the group is
    still open on the order. Never raises (a savepoint)."""
    found = spec_of(event.get("kind") or "", str(event.get("text") or ""), "red")
    if found is None or not event.get("order_id"):
        return
    group = found[3][0]
    conn.execute("SAVEPOINT alert_task_close")
    try:
        from . import order_alerts
        still = order_alerts._open_red_where(conn, event["order_id"], lambda e: e["id"] != event["id"] and (
            (spec_of(e["kind"], e["text"], "red") or (None, None, None, (None,)))[3][0] == group))
        if not still:
            close_group(conn, event["order_id"], group, now, "причина устранена")
        conn.execute("RELEASE SAVEPOINT alert_task_close")
    except Exception:                                                    # noqa: BLE001 - the record is resolved all the same
        conn.execute("ROLLBACK TO SAVEPOINT alert_task_close")
        conn.execute("RELEASE SAVEPOINT alert_task_close")
        log.exception("the task of the resolved alert %s", event.get("id"))
