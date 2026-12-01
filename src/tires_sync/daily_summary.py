"""The morning summary: a few lines with the figures of the day for the owners only (the owner 2026-11-07: the owner and Заман see it, never a
partner) — the owner's login of the alerts and the active users of the role «owner» (order_alerts.owner_people). Off until the owner switches
it on; once a day after 9:00 Moscow time from the hourly tick (`orders-tick`). Today it is a row of their bell for a day (_to_bell,
critical.note_once); while Telegram takes not only critical news (critical.telegram_allowed) it goes to their Telegram instead: the owner's chat
of the failure alerts and the saved chats of the other owners. The day is marked before sending so it never goes twice. The figures are those of
the day dashboard (`analytics.day_numbers`; «ждут ответа» is the panel's one, chats.waiting_total); nothing is sent to a client."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, List, Optional

from . import analytics, connections, notify, order_notify, store
from .secretbox import SecretKeyError
from .transport import Transport, urllib_transport

ON_KEY, SENT_KEY = "daily_summary_on", "daily_summary_sent"
SEND_FROM_HOUR, SEND_UNTIL_HOUR = 9, 12           # Moscow time: a summary switched on in the evening waits for the next morning


def is_on(conn) -> bool:
    return store.get_state(conn, ON_KEY) == "1"


def set_on(conn, on: bool, now: str, author: str) -> None:
    store.set_state(conn, ON_KEY, "1" if on else "")
    store.write_audit(conn, now, author, "daily_summary", {"on": bool(on)})


def _rub(value) -> str:
    return "{:,.0f}".format(float(value or 0)).replace(",", " ") + " ₽"


def text(conn, now: datetime) -> str:
    """3–6 lines: the orders, yesterday's and the week's money, the chats."""
    day = analytics.day_numbers(conn, now, without_points=True)        # the chats of the points' accounts are the points' (2026-11-03)
    yesterday = now.date() - timedelta(days=1)
    money_y = analytics.money(conn, yesterday.isoformat(), yesterday.isoformat())
    week = analytics.money(conn, (yesterday - timedelta(days=6)).isoformat(), yesterday.isoformat())     # seven whole days up to yesterday
    lines = ["Доброе утро! Сводка на %s." % now.strftime("%d.%m"),
             "Заказы: в работе %d, просрочено %d, новых сегодня %d." % (day["orders_open"], day["orders_overdue"], day["orders_new_today"]),
             "Вчера: выручка %s, прибыль %s." % (_rub(money_y["revenue"]), _rub(money_y["profit"])),
             "За 7 дней по вчера: выручка %s, прибыль %s." % (_rub(week["revenue"]), _rub(week["profit"])),
             "Чаты: непрочитанных %d, ждут ответа %d." % (day["chats_unread"], day["chats_waiting"])]    # «Ждут ответа» as the menu (п. 7)
    return "\n".join(lines)


def _recipients(conn, box, http) -> List[Callable[[str], None]]:
    """The owners of the bell (order_alerts.owner_people): the owner's chat of the failure alerts and every other owner with a saved Telegram chat;
    never a partner or anybody else (the owner 2026-11-07)."""
    from . import order_alerts
    found = []
    owner = notify.notifier_for(conn, box, http=http)
    seen = set()
    if owner is not None:
        found.append(owner)
        seen.add(str(connections.get_config(conn, "telegram", 0).get("chat_id") or ""))
    chats = order_notify.user_chats(conn)
    owners = [x for x in order_alerts.owner_people(conn) if x != order_notify.get_owner_login(conn)]   # the owner: the alerts' chat above only
    token = connections.get_secret(conn, box, "telegram", 0, "bot_token") if box is not None and any(p in chats for p in owners) else ""
    for login in owners:
        if login in chats and token and chats[login] not in seen:         # a chat shared with the owner (a group) gets it once
            seen.add(chats[login])
            found.append(lambda body, chat=chats[login]: notify.send_message(token, chat, body, http=http))
    return found


BELL_KEY = "daily_summary_bell"                 # app_state: the day whose summary is a row of the owners' bell (critical.note_once)


def _to_bell(conn, now: datetime, today: str) -> Optional[str]:
    """The summary as a row «Оповещение» of both owners' bell (order_alerts.owner_people), never Telegram nor VK; once a day: the day's mark
    and the row are written together, so a busy base loses none and doubles none (the next tick of the morning writes it)."""
    from . import critical, order_alerts
    if store.get_state(conn, BELL_KEY) == today:
        return None
    people = order_alerts.owner_people(conn)
    at = now.isoformat(timespec="seconds")
    done = critical.note_once(conn, BELL_KEY, today, people, text(conn, now), at, critical.day_later(at))     # a day in the bell (2026-11-07)
    if done == "already":
        return None
    if done == "failed":
        return "сводка: не записана в колокольчик (база занята), следующий тик утра повторит"
    return "сводка: в колокольчик администраторов (%d)" % len(people)


def _period_drafts(conn, now: datetime, box, http) -> Optional[str]:
    """The drafts of the week / month report whose time has come and their cards to Telegram (the owner 2026-12-01); a failure is only a
    line, the summary goes on."""
    try:
        from . import period_report
        return period_report.tick(conn, now, box=box, http=http)
    except Exception as err:      # noqa: BLE001
        conn.rollback()
        return "предупреждение: черновик отчёта за период не сделан (%s: %s)" % (type(err).__name__, str(err)[:120])


def maybe_send(conn, box, now: datetime, http: Transport = urllib_transport) -> Optional[str]:
    """Send the summary when it is on, it is between 9:00 and 12:00 in Moscow and it has not gone today. Returns what happened (None: not its time).
    The day is marked first: a second tick of the same day sends nothing, even when this one failed.
    The same hourly tick makes the drafts of «Отчёт за период» (period_report.tick; its own failure never stops the summary)."""
    drafts = _period_drafts(conn, now, box, http)
    if drafts:
        print(drafts)
    if not is_on(conn) or not SEND_FROM_HOUR <= now.hour < SEND_UNTIL_HOUR:
        return None
    today = now.date().isoformat()
    if store.get_state(conn, SENT_KEY) == today:
        return None
    from . import critical
    if not critical.telegram_allowed(False):                    # not critical (the owner 2026-11-06): Telegram gets it no more, the owners' bell
        return _to_bell(conn, now, today)                       # does (lane/digest-bell)
    store.set_state(conn, SENT_KEY, today)
    body = text(conn, now)
    sent, failed = 0, 0
    try:
        recipients = _recipients(conn, box, http)
    except SecretKeyError:
        recipients = []
    for send in recipients:
        try:
            send(body)
            sent += 1
        except notify.NotifyError:
            failed += 1
    return "сводка: отправлено %d, не ушло %d" % (sent, failed)
