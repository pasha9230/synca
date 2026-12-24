"""«Главная → Что сделать» (the owner 2026-12-23, the navigation, step 7): the cards of what waits for an action, for this person's role.

Every number is one the panel counts already somewhere (the menu's counters, the bell, the pages themselves); nothing new is counted, no
rule of money is here, no sum is shown. A card stands only when its number is above 0 and the person may open its page (nav_catalog.visible:
the same check as the menu), so each role sees its own. A broken counter never breaks the page: its card is left out.

A card: {key, level (red | amber | "" ), n, title, detail, href, action}; the red ones first."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, List

from . import nav_catalog

log = logging.getLogger(__name__)
ORDER = {"red": 0, "amber": 1, "": 2}


def _safe(count: Callable[[], int]) -> int:
    try:
        return int(count() or 0)
    except Exception:                                               # noqa: BLE001 - a counter is never worth the page
        log.exception("a counter of «Что сделать» failed")
        return 0


def _may(key: str) -> bool:
    return nav_catalog.visible(nav_catalog.BY_KEY[key])


def cards(conn, login: str, local: datetime, day: dict, app_author: str) -> List[dict]:
    """The cards of «Что сделать» for the person `login` (Moscow `local`); `day` — analytics.day_numbers of the same page."""
    out = []

    def card(key, level, n, title, detail, href, action="Открыть"):
        if n > 0:
            out.append({"key": key, "level": level, "n": n, "title": title, "detail": detail, "href": href, "action": action})

    if _may("alerts"):
        def reds():
            from .routes_alerts import grouped_once             # the red ROWS of «Уведомления» (one per order): as the page
            return sum(1 for r in grouped_once(conn, login) if r["level"] == "red")
        card("alerts", "red", _safe(reds), "Красные уведомления", "сбой или срок: кто-то должен разобраться", "/alerts")
    if _may("system_status"):
        def system_red():
            from .common import now
            from .system_status import alarm_count               # the red checks of /health and the services in a pause
            return alarm_count(conn, now().replace(tzinfo=None))
        card("system", "red", _safe(system_red), "Сбой в работе системы", "что-то из обменов не работает: посмотрите, что именно",
             "/history/system")
    if _may("orders"):
        card("overdue", "red", day.get("orders_overdue") or 0, "Просроченные заказы", "дольше срока своего этапа", "/orders")
    if _may("chats"):
        from . import _chat_wait                                 # the menu's number of «Чаты»: what its link opens
        card("chats", "red", _safe(lambda: _chat_wait(conn)), "Чаты без ответа", "клиенты написали, ответа ещё нет", "/chats")
    if _may("tasks"):
        def tasks_count():
            from . import tasks_counter                         # as the menu's number of «Задачи» (once per request)
            return tasks_counter(conn, login, app_author, False)
        got = None
        try:
            got = tasks_count()
        except Exception:                                       # noqa: BLE001
            log.exception("a counter of «Что сделать» failed")
        if got:
            card("tasks", "red" if got["late"] else "amber", got["count"], "Мои задачи на сегодня",
                 "из них просрочено: %d" % got["late"] if got["late"] else "срок сегодня", "/tasks")
    if _may("orders"):
        from . import b2b_new                                   # the menu's number of «Заказы» (once per request)
        card("b2b_new", "amber", _safe(lambda: b2b_new(conn)), "Новые B2B-заказы", "ещё не обработаны", "/orders")
    if _may("b2b_requests"):
        from . import b2b_requests                              # the menu's number of «B2B» (once per request)
        card("b2b_requests", "amber", _safe(lambda: b2b_requests(conn)), "Заявки B2B", "ждут ответа", "/b2b/requests")
    if _may("handovers"):
        from . import _handovers_new
        card("handovers", "amber", _safe(lambda: _handovers_new(conn)), "Переданы точками", "клиенты ждут, кто возьмёт", "/handovers")
    if _may("orders_inbox"):
        def inbox():
            from .. import order_manager
            return order_manager.new_count(conn)
        card("inbox", "amber", _safe(inbox), "Вопросы точек", "вопросы точек боту и сообщения, которые не ушли", "/orders/inbox")
    if _may("deliveries"):
        def delivery_alerts():
            from .routes_alerts import delivery_alerts          # the same list as the bell's rows of the deliveries (once per request)
            return len(delivery_alerts(conn, local.date().isoformat()))
        card("delivery", "amber", _safe(delivery_alerts), "Тревоги доставки", "водитель отметил или рейс не выполнен", "/deliveries")
    if _may("km"):
        def km():
            from .. import km_queue
            return km_queue.count(conn)                         # = len(queue): the ids only, not the lines of the orders
        card("km", "", _safe(km), "Ждут списания КМ", "коды маркировки проданных шин", "/orders/km")
    if _may("supplier_returns"):
        def returns():
            from .. import supplier_returns
            from .common import once
            return once("supplier_returns_wait", lambda: supplier_returns.waiting_count(conn))
        card("supplier_returns", "amber", _safe(returns), "Возвраты ждут письма", "согласовать с поставщиком возврат и забор",
             "/supplier/returns?st=wait")
    return sorted(out, key=lambda c: ORDER[c["level"]])
