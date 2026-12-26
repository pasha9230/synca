"""«Календарь» (the owner 2026-12-01, the system map §3 «Один календарь»): every date the panel already keeps, in one view — read where it
lives, never copied into a table of its own, nothing written. The sources (TYPES):

- task: «Задачи» (callback_task.due_at): open, late (red) and done (grey); a cancelled one is not shown;
- delivery: the delivery day of WebMIM (order_card.delivery_date) of an order on «Заказ оформлен» / «Едет на точку»; past it and no «Приехал»
  it is late — the point's reminder «Заказ должен был приехать» and the office's task (arrival_remind) come of it; an order that has
  arrived (order_arrival) keeps its day, done;
- reserve: the end of the reservation (order_card.reserve_until) of an order «На точке, ждём клиента»;
- oth: the seventh day on «На ОТХ» (order_oth.ask_due: the day it entered is the first) — the order goes to «Согласование возврата»;
- return: the agreed day of the return to the supplier (oth_return_plan.return_date), done when the act МХ-3 is signed;
- stage: the limit of a stage («Настройки заказов», order_stage.limit_hours) counted from the moment the order entered it (the office only);
- autosend: «Автосообщение клиенту» (order_autosend.due_at), waiting or sent (the office only: a point never sees them);
- won: a deal closed — the order entered a «успешный» stage («Выполнено», «Отправлен в ТК») that day;
- report: the end of a week / a month: «Финансы → Отчёт за период» (period_report), closed or a draft to close (the owner and the
  partner with the money right, as «Финансы»);
- field: the date of an own field of an order or a client («Настройки заказов → Поля и задачи», custom_fields; the office only, a hidden
  field not shown; a client's date falls out when a filter of a person, a point or an account is on);
- payout, adjust: the payments to the points («Рассчитан», «Закрыть расчёт по дату») and the office's «Корректировка» of «Выплаты точкам»
  (the money right, as «Выплаты точкам»);
- wait: «Лист ожидания» (order_wait) of an order now on «Ожидает наличие», its current stay: the day the offer went to the client (the
  journal's TOLD / TOLD_ANALOG, or the words a manager sent from the form of its task) with «Ждём ответ клиента» that day while no answer came
  (the task «Клиент ответил…», or «Клиент ответил» of «Клиент молчит»; no term of an answer: the days since are said), else the day the task
  «Позиция появилась» / «Есть аналоги» was made, else one event «В листе ожидания с …» on the day it entered the stage (audit 2026-12-04).

Not here, there is no date of it in the base: the reminders of the stage rules
(order_task: no term), the points' own reminders as they were shown (they follow the delivery day: the event «Доставка»).

Who sees what (Scope): a point only its own point's orders and its own tasks (as «Задачи»), never the accounts, the stage limits, the
autosends nor any money; the office the orders of all the points and the tasks as on «Задачи → Все»; another person (the observer) the
orders and only the own tasks. The filters (type, person, point, account) narrow: an event with no such attribute (a report has no point)
falls out when that filter is on."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from . import order_oth, tasks

# key: (the name, the colour of the stages' palette); the order is the order of the legend and of one day's events
TYPES = {
    "task": ("Задача", "violet"),
    "delivery": ("Доставка", "orange"),
    "reserve": ("Срок резерва", "green"),
    "oth": ("ОТХ: 7-й день", "gray"),
    "return": ("Возврат поставщику", "brown"),
    "stage": ("Срок этапа", "amber"),
    "autosend": ("Автосообщение", "sky"),
    "won": ("Сделка закрыта", "green-dark"),
    "report": ("Отчёт за период", "blue"),
    "payout": ("Выплата точке", "teal"),
    "adjust": ("Корректировка точке", "red"),
    "field": ("Дата из поля", "violet-light"),
    "wait": ("Лист ожидания", "amber-dark"),
}
OFFICE_TYPES = frozenset({"stage", "autosend", "field"})     # never a point's («Свои поля» are the office's)
MONEY_TYPES = frozenset({"payout", "adjust"})       # the money right («Выплаты точкам»)
FINANCE_TYPES = frozenset({"report"})               # «Финансы»: the owner and the partner with the money right
CAN_BE_LATE = frozenset({"task", "delivery", "reserve", "oth", "return", "stage", "autosend", "report"})
OVERDUE_DAYS = 365                                   # «Просрочено» looks back this far
MAX_DAYS = 62                                        # one request reads at most this many days
WAY = ("placed", "moving")
NO_STAGE = ("new", "talk", "wait")                   # an order not placed yet: its delivery day says nothing


@dataclass
class Scope:
    """What the person may see. point: the point of a manager (or of the owner working as a point); office: «Задачи → Все» (may_take);
    money / finance: as «Выплаты точкам» / «Финансы»."""
    login: str
    owner_login: str = "owner"
    point: Optional[int] = None
    as_point: Optional[int] = None
    office: bool = False
    money: bool = False
    finance: bool = False

    def types(self) -> List[str]:
        out = []
        for key in TYPES:
            if self.point is not None and (key in OFFICE_TYPES or key in MONEY_TYPES or key in FINANCE_TYPES):
                continue
            if key in OFFICE_TYPES and not self.office:
                continue
            if key in MONEY_TYPES and not self.money:
                continue
            if key in FINANCE_TYPES and not self.finance:
                continue
            out.append(key)
        return out


@dataclass
class Filters:
    types: List[str] = field(default_factory=list)   # empty: all the scope's
    person: str = ""                                  # a login: the task's assignee, the order's responsible
    point: Optional[int] = None
    account: Optional[int] = None

    def narrows(self) -> bool:
        return bool(self.person or self.point is not None or self.account is not None)


def _d(day: str) -> date:
    return date.fromisoformat(str(day)[:10])


def _ru(day: str) -> str:
    return "%s.%s" % (day[8:10], day[5:7])


def _hm(text) -> str:
    text = str(text or "").strip()
    return text[:5] if len(text) >= 5 and text[2] == ":" and text[:2].isdigit() and text[3:5].isdigit() else ""


def _event(day: str, kind: str, title: str, **more) -> dict:
    out = {"day": day[:10], "time": "", "type": kind, "type_label": TYPES[kind][0], "color": TYPES[kind][1], "title": title, "note": "",
           "href": "", "late": False, "done": False, "order_id": None, "point_id": None, "person": "", "account_id": None}
    out.update(more)
    return out


# ---- the orders ------------------------------------------------------------------------------------------------------------------------

ACCOUNT_OF = "(SELECT a.account_id FROM avito_chat a WHERE a.order_id = c.id ORDER BY a.id LIMIT 1)"   # orders.origin_labels' account


def _order_where(sc: Scope, f: Filters) -> tuple:
    """The conditions on order_card c of what the person sees and filters."""
    where, args = [], []
    if sc.point is not None:
        where.append("c.point_id = ?")
        args.append(sc.point)
    if f.point is not None:
        where.append("c.point_id = ?")
        args.append(f.point)
    if f.person:
        where.append("c.responsible = ?")
        args.append(f.person)
    if f.account is not None and sc.point is None:
        where.append(ACCOUNT_OF + " = ?")
        args.append(f.account)
    return where, args


def _orders(conn, sc: Scope, f: Filters, extra: str, args: list, columns: str = "", join: str = "") -> list:
    where, more = _order_where(sc, f)
    sql = ("SELECT c.id, c.webmim_number, c.client_name, c.point_id, COALESCE(p.name, ''), c.responsible, %s, s.code, s.name, s.kind%s "
           "FROM order_card c JOIN order_stage s ON s.id = c.stage_id %s LEFT JOIN point p ON p.id = c.point_id WHERE %s ORDER BY c.id"
           % (ACCOUNT_OF if sc.point is None else "NULL", ", " + columns if columns else "", join, " AND ".join([extra] + where)))
    out = []
    for row in conn.execute(sql, args + more):
        card = {"id": row[0], "number": str(row[1] or row[0]), "client": row[2] or "", "point_id": row[3], "point": row[4],
                "responsible": row[5] or "", "account_id": row[6], "code": row[7], "stage": row[8], "kind": row[9], "more": row[10:]}
        out.append(card)
    return out


def _of_order(day: str, kind: str, card: dict, title: str, sc: Scope, **more) -> dict:
    who = card["client"]
    note = " · ".join(x for x in (who, "точка «%s»" % card["point"] if card["point"] and sc.point is None else "") if x)
    return _event(day, kind, "%s №%s" % (title, card["number"]), note=more.pop("note", note), href="/orders/%d" % card["id"],
                  order_id=card["id"], point_id=card["point_id"], person=card["responsible"], account_id=card["account_id"], **more)


def _deliveries(conn, start, end, today, sc, f) -> List[dict]:
    out = []
    rows = _orders(conn, sc, f, "c.delivery_date != '' AND c.delivery_date >= ? AND c.delivery_date <= ? AND s.code NOT IN (%s)"
                   % ",".join("?" * len(NO_STAGE)), [start, end] + list(NO_STAGE),
                   "c.delivery_date, c.delivery_time, (SELECT r.arrived_at FROM order_arrival r WHERE r.order_id = c.id AND r.undone_at IS NULL "
                   "AND r.none_at IS NULL)")
    for card in rows:
        planned, at, arrived = card["more"]
        if card["code"] in WAY:
            late = planned[:10] < today
            note = ("Не отмечен «Приехал»" + ("" if sc.point is not None else ": точке напоминается, офису — задача через 3 дня")) if late else ""
            out.append(_of_order(planned, "delivery", card, "Доставка", sc, time=_hm(at), late=late,
                                 **({"note": note} if note else {})))
        elif arrived and card["kind"] != "lost":
            out.append(_of_order(planned, "delivery", card, "Доставка", sc, time=_hm(at), done=True,
                                 note="Приехал %s" % _ru(arrived[:10])))
    return out


def _reserves(conn, start, end, today, sc, f) -> List[dict]:
    rows = _orders(conn, sc, f, "s.code = 'at_point' AND c.reserve_until != '' AND c.reserve_until >= ? AND c.reserve_until <= ?",
                   [start, end], "c.reserve_until")
    return [_of_order(card["more"][0], "reserve", card, "Срок резерва", sc, late=card["more"][0][:10] < today) for card in rows]


def _oth(conn, start, end, today, sc, f) -> List[dict]:
    """The seventh day on «На ОТХ» (the day it entered is the first): ask_due's day, of the orders ask_seventh_day moves — those of
    order_oth._HELD_SQL (no agreed return, no pieces marked returned, not to another city) that entered since the first tick of the rule
    (order_oth.SINCE_KEY; none before it ticked), with a point, not the point's own sale nor kept «не возвращаем»."""
    since = order_oth.store_value(conn, order_oth.SINCE_KEY)
    if not since:
        return []
    first = (_d(start) - timedelta(days=order_oth.HOLD_DAYS)).isoformat()
    last = (_d(end) - timedelta(days=order_oth.HOLD_DAYS)).isoformat()
    rows = _orders(conn, sc, f, "c.id IN (SELECT h.id FROM (%s) h) AND c.point_id IS NOT NULL AND substr(c.entered_at, 1, 10) >= ? "
                   "AND substr(c.entered_at, 1, 10) <= ?" % order_oth._HELD_SQL, [since, first, last], "c.entered_at")
    from . import order_points
    out, own = [], {}
    for card in rows:
        if card["point_id"] not in own:
            own[card["point_id"]] = order_points.own_sales(conn, card["point_id"])
        if card["id"] in own[card["point_id"]] or order_oth._kept(conn, {"id": card["id"], "entered_at": card["more"][0]}):
            continue                                 # a point's own sale and «не возвращаем» never move
        day = (_d(card["more"][0]) + timedelta(days=order_oth.HOLD_DAYS)).isoformat()
        out.append(_of_order(day, "oth", card, "ОТХ 7-й день", sc, time=order_oth.ASK_AT, late=day < today,
                             note="Уходит в «Согласование возврата»; накануне — «Срок хранения ОТХ истекает завтра»"))
    return out


def _returns(conn, start, end, today, sc, f) -> List[dict]:
    rows = _orders(conn, sc, f, "r.return_date >= ? AND r.return_date <= ?", [start, end], "r.return_date, r.signed_at",
                   join="JOIN oth_return_plan r ON r.order_id = c.id")
    out = []
    for card in rows:
        day, signed = card["more"]
        out.append(_of_order(day, "return", card, "Отдать поставщику", sc, done=bool(signed), late=not signed and day[:10] < today,
                             note="Акт МХ-3 подписан" if signed else "Акт МХ-3, шины отдать поставщику"))
    return out


def _stage_limits(conn, start, end, now, sc, f) -> List[dict]:
    """The moment an order passes the limit of its stage (the open stages with a limit): entered_at + limit_hours."""
    rows = _orders(conn, sc, f, "s.kind = 'open' AND s.limit_hours > 0 AND c.entered_at != ''", [], "c.entered_at, s.limit_hours")
    out = []
    for card in rows:
        try:
            due = datetime.fromisoformat(str(card["more"][0])[:19]) + timedelta(hours=int(card["more"][1]))
        except ValueError:
            continue
        day = due.date().isoformat()
        if start <= day <= end:
            out.append(_of_order(day, "stage", card, "Срок этапа «%s»" % card["stage"], sc, time=due.strftime("%H:%M"),
                                 late=due.strftime("%Y-%m-%dT%H:%M") < now[:16], note="Лимит этапа %d ч" % int(card["more"][1])))
    return out


def _autosends(conn, start, end, now, sc, f) -> List[dict]:
    rows = _orders(conn, sc, f, "x.due_at >= ? AND x.due_at < ? AND x.status IN ('pending', 'sending', 'waiting', 'sent')",
                   [start, (_d(end) + timedelta(days=1)).isoformat()], "x.due_at, x.status, x.kind",
                   join="JOIN order_autosend x ON x.order_id = c.id")
    out = []
    for card in rows:
        due, status, kind = card["more"]
        sent = status == "sent"
        out.append(_of_order(due, "autosend", card, "Автосообщение клиенту", sc, time=due[11:16], done=sent,
                             late=not sent and due[:16] < now[:16], note="Отправлено" if sent else "Ждёт отправки"))
    return out


def _won(conn, start, end, sc, f) -> List[dict]:
    rows = _orders(conn, sc, f, "s.kind = 'won' AND c.entered_at >= ? AND c.entered_at < ?",
                   [start, (_d(end) + timedelta(days=1)).isoformat()], "c.entered_at")
    return [_of_order(card["more"][0], "won", card, "«%s»" % card["stage"], sc, time=str(card["more"][0])[11:16], done=True) for card in rows]


def _waits(conn, start, end, today, sc, f) -> List[dict]:
    """«Лист ожидания» of the orders now on «Ожидает наличие» (their current stay, as order_wait keys it): read only, see the head."""
    from . import order_wait as ow
    out = []
    for card in _orders(conn, sc, f, "s.code = 'wait'", [], "c.entered_at"):
        stay = str(card["more"][0] or "")
        told = conn.execute("SELECT at FROM order_event WHERE order_id = ? AND kind = 'chat' AND (text LIKE ? OR text LIKE ?) AND at >= ? "
                            "ORDER BY at LIMIT 1", (card["id"], ow.TOLD + "%", ow.TOLD_ANALOG + "%", stay)).fetchone()
        sent = [told[0]] if told else []
        task = None
        for task_id, made, title, status in conn.execute(
                "SELECT id, created_at, title, status FROM order_task WHERE order_id = ? AND rule_id IN (?, ?) AND entered_at = ? ORDER BY created_at, id",
                (card["id"], ow.TASK_EXACT, ow.TASK_ANALOG, stay)).fetchall():
            task = task or (made, title, status)
            log = conn.execute("SELECT at FROM chat_send_log WHERE token = ? AND status = 'sent'", ("o%dt%d" % (card["id"], task_id),)).fetchone()
            if log:
                sent.append(log[0])
        if sent:
            at = min(sent)
            day = at[:10]
            if not start <= day <= end:
                continue
            out.append(_of_order(at, "wait", card, "Лист ожидания: предложение отправлено, заказ", sc, time=_hm(at[11:16]), done=True))
            answered = conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND entered_at = ? AND (rule_id = ? OR (rule_id = ? AND result = ?)) LIMIT 1",
                                    (card["id"], stay, ow.TASK_REPLY, ow.TASK_SILENT, ow.ANSWERED)).fetchone()
            if not answered:
                days = max((_d(today) - _d(day)).days, 0)
                out.append(_of_order(at, "wait", card, "Лист ожидания: ждём ответ клиента, заказ", sc, time=_hm(at[11:16]),
                                     note="Лист ожидания: ждём ответ с %s, прошло дней: %d" % (_ru(day), days)))
        elif task:
            if start <= task[0][:10] <= end:
                out.append(_of_order(task[0], "wait", card, "Лист ожидания: задача поставлена, заказ", sc, time=_hm(task[0][11:16]),
                                     done=task[2] != "pending", note="Задача «%s»" % task[1]))
        elif stay and start <= stay[:10] <= end:
            out.append(_of_order(stay, "wait", card, "В листе ожидания с %s: заказ" % _ru(stay[:10]), sc))
    return out


# ---- the tasks -------------------------------------------------------------------------------------------------------------------------

def _tasks(conn, start, end, now, sc, f) -> List[dict]:
    """As «Задачи» sees them: the office all (as «Все»), a point its own, anyone else its own; done ones grey, cancelled never."""
    where, args = tasks._scope(conn, tab="all" if sc.office else "mine", login=sc.login, owner_login=sc.owner_login,
                               point=sc.point is not None, to=f.person, kind="", as_point=sc.as_point)
    where = ["cancelled_at IS NULL", "due_at >= ?", "due_at < ?"] + where
    args = [start, (_d(end) + timedelta(days=1)).isoformat()] + args
    if f.point is not None:
        where.append("(order_id IN (SELECT id FROM order_card WHERE point_id = ?) OR assignee IN (%s))" % tasks.MANAGERS)
        args += [f.point, f.point]
    if f.account is not None and sc.point is None:
        where.append("(chat_row IN (SELECT id FROM avito_chat WHERE account_id = ?) OR order_id IN (SELECT c.id FROM order_card c WHERE %s = ?))"
                     % ACCOUNT_OF)
        args += [f.account, f.account]
    out = []
    for row in conn.execute("SELECT %s FROM callback_task WHERE %s ORDER BY due_at, id" % (tasks.COLUMNS, " AND ".join(where)), args):
        t = tasks._row(row)
        done = bool(t["done_at"])
        if t["order_id"]:
            href = "/orders/%d" % t["order_id"]
        elif t["chat_row"] and sc.point is None:
            href = "/chats/%d" % t["chat_row"]
        elif t["client_id"] and sc.point is None:
            href = "/clients/%d" % t["client_id"]
        else:
            href = "/tasks" + ("?view=done" if done else "")
        title = t["kind_label"] + (": " + t["title"] if t["title"] else "")
        out.append(_event(t["due_at"], "task", title, time=t["due_at"][11:16], note=t["note"], href=href, done=done, color=t["color"],
                          late=not done and t["due_at"] < now[:16], order_id=t["order_id"], person=t["assignee"], task_id=t["id"], created_by=t["created_by"]))
    return out


# ---- the own fields --------------------------------------------------------------------------------------------------------------------

def _fields(conn, start, end, sc, f) -> List[dict]:
    from . import custom_fields
    found = custom_fields.date_values(conn, start, end)
    orders_ids = sorted({v["entity_id"] for v in found if v["entity"] == "order"})
    cards = {c["id"]: c for c in _orders(conn, sc, f, "c.id IN (%s)" % ",".join("?" * len(orders_ids)), orders_ids)} if orders_ids else {}
    client_ids = sorted({v["entity_id"] for v in found if v["entity"] == "client"}) if not f.narrows() else []
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM client WHERE merged_into IS NULL AND id IN (%s)"
                                             % ",".join("?" * len(client_ids)), client_ids)} if client_ids else {}
    out = []
    for v in found:
        if v["entity"] == "order" and v["entity_id"] in cards:
            out.append(_of_order(v["day"], "field", cards[v["entity_id"]], "«%s»:" % v["field"]["name"], sc))
        elif v["entity"] == "client" and v["entity_id"] in names:
            out.append(_event(v["day"], "field", "«%s»: клиент №%d" % (v["field"]["name"], v["entity_id"]), note=names[v["entity_id"]] or "",
                              href="/clients/%d" % v["entity_id"]))
    return out


# ---- the money -------------------------------------------------------------------------------------------------------------------------

def _rub(amount) -> str:
    value = round(float(amount or 0))
    return "%s%s ₽" % ("−" if value < 0 else "", "{:,}".format(abs(value)).replace(",", " "))


def _point_names(conn) -> Dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}


def _payouts(conn, start, end, sc, f) -> List[dict]:
    if f.person or f.account is not None:
        return []
    names, out = _point_names(conn), []
    closed = set()                                   # «Закрыть расчёт по дату» writes point_paid rows too: shown once, as the closing
    for (detail,) in conn.execute("SELECT detail FROM point_close WHERE cancelled_at IS NULL"):
        try:
            closed.update(int(i) for i in (json.loads(detail or "{}").get("ids") or []))
        except (ValueError, TypeError, AttributeError):
            continue
    more, args = ("AND point_id = ? ", [f.point]) if f.point is not None else ("", [])
    nxt = (_d(end) + timedelta(days=1)).isoformat()
    sums: Dict[tuple, list] = {}
    for row_id, pid, at, amount in conn.execute(
            "SELECT id, point_id, paid_at, amount FROM point_paid WHERE cancelled_at IS NULL AND paid_at >= ? AND paid_at < ? %s"
            "ORDER BY paid_at, id" % more, [start, nxt] + args):
        if row_id not in closed:
            got = sums.setdefault((pid, at), [0.0, 0])
            got[0] += float(amount)
            got[1] += 1
    for (pid, at), (total, count) in sums.items():
        out.append(_event(at, "payout", "Рассчитан: точка «%s» — %s" % (names.get(pid, pid), _rub(total)), time=str(at)[11:16], done=True,
                          note="Позиций: %d" % count, href="/points/payouts?tab=history&from=%s&to=%s" % (at[:10], at[:10]), point_id=pid))
    for pid, upto, at, total in conn.execute(
            "SELECT point_id, upto, at, amount FROM point_close WHERE cancelled_at IS NULL AND at >= ? AND at < ? %s ORDER BY at" % more,
            [start, nxt] + args):
        who = "точка «%s»" % names.get(pid, pid) if pid is not None else "все точки"
        if pid is None and f.point is not None:
            continue
        out.append(_event(at, "payout", "Закрыт расчёт по %s: %s — %s" % (_ru(upto), who, _rub(total)), time=str(at)[11:16], done=True,
                          href="/points/payouts?tab=history", point_id=pid))
    return out


def _adjusts(conn, start, end, sc, f) -> List[dict]:
    if f.person or f.account is not None:
        return []
    names, more, args = _point_names(conn), "", []
    if f.point is not None:
        more, args = "AND a.point_id = ? ", [f.point]
    out = []
    for adj_id, pid, day, amount, reason, fixed in conn.execute(
            "SELECT a.id, a.point_id, a.day, a.amount, a.reason, (SELECT x.amount FROM point_item_fix x WHERE x.point_id = a.point_id "
            "AND x.item = 'adj:' || a.id AND x.undone_at IS NULL ORDER BY x.id DESC LIMIT 1) FROM point_adjust a "
            "WHERE a.day >= ? AND a.day <= ? %sORDER BY a.day, a.id" % more, [start, end] + args):
        shown = amount if fixed is None else fixed
        out.append(_event(day, "adjust", "Корректировка: точка «%s» — %s%s" % (names.get(pid, pid), "+" if shown > 0 else "", _rub(shown)),
                          note=reason + (" (сумма изменена офисом)" if fixed is not None else ""), done=True,
                          href="/points/payouts?tab=adjust&from=%s&to=%s" % (day, day), point_id=pid))
    return out


def _reports(conn, start, end, today, sc, f) -> List[dict]:
    """The end of every week (Sunday) and month in the period: its report — closed, a draft to close, or none made."""
    if f.narrows():
        return []
    from . import period_report as pr
    draft_time = pr.settings(conn)["draft_time"]
    out, seen = [], set()
    day = _d(start)
    while day <= _d(end):
        for kind in ("week", "month"):
            first, last = pr.span(kind, day.isoformat())
            if last != day.isoformat() or (kind, first) in seen:
                continue
            seen.add((kind, first))
            kept = pr.find(conn, kind, first, last)
            if kept and kept["status"] == "closed":
                state, done, late = "закрыт", True, False
            elif kept:
                state, done, late = "черновик — закрыть", False, last < today
            else:
                state, done, late = "отчёт появится в %s" % draft_time if last >= today else "отчёта нет", False, False
            href = "/finance/report/%d" % kept["id"] if kept and kept["status"] == "closed" else "/finance/report?kind=%s&from=%s" % (kind, first)
            out.append(_event(last, "report", "Отчёт за %s %s–%s: %s" % ("неделю" if kind == "week" else "месяц", _ru(first), _ru(last), state),
                              time=draft_time, done=done, late=late, href=href))
        day += timedelta(days=1)
    return out


# ---- together --------------------------------------------------------------------------------------------------------------------------

def events(conn, start: str, end: str, now: str, sc: Scope, f: Optional[Filters] = None) -> List[dict]:
    """The events of the days start..end (ISO, both in), by day, time and type. `now`: Moscow «ГГГГ-ММ-ДДTЧЧ:ММ…»."""
    f = f or Filters()
    allowed = sc.types()
    wanted = [t for t in (f.types or allowed) if t in allowed]
    today = now[:10]
    found: List[dict] = []
    readers = {
        "task": lambda: _tasks(conn, start, end, now, sc, f),
        "delivery": lambda: _deliveries(conn, start, end, today, sc, f),
        "reserve": lambda: _reserves(conn, start, end, today, sc, f),
        "oth": lambda: _oth(conn, start, end, today, sc, f),
        "return": lambda: _returns(conn, start, end, today, sc, f),
        "stage": lambda: _stage_limits(conn, start, end, now, sc, f),
        "autosend": lambda: _autosends(conn, start, end, now, sc, f),
        "won": lambda: _won(conn, start, end, sc, f),
        "report": lambda: _reports(conn, start, end, today, sc, f),
        "payout": lambda: _payouts(conn, start, end, sc, f),
        "adjust": lambda: _adjusts(conn, start, end, sc, f),
        "field": lambda: _fields(conn, start, end, sc, f),
        "wait": lambda: _waits(conn, start, end, today, sc, f),
    }
    for kind in wanted:
        found += readers[kind]()
    order = {k: i for i, k in enumerate(TYPES)}
    found.sort(key=lambda e: (e["day"], e["time"] or "99", order[e["type"]], e["title"]))
    return found


def overdue(conn, now: str, sc: Scope, f: Optional[Filters] = None) -> List[dict]:
    """«Просрочено»: what is late now (red), the oldest first, over the last OVERDUE_DAYS days."""
    today = _d(now[:10])
    f = f or Filters()
    late = Filters(types=[t for t in (f.types or list(TYPES)) if t in CAN_BE_LATE] or ["-"], person=f.person, point=f.point, account=f.account)
    return [e for e in events(conn, (today - timedelta(days=OVERDUE_DAYS)).isoformat(), today.isoformat(), now, sc, late) if e["late"]]


# ---- the grid --------------------------------------------------------------------------------------------------------------------------

def span(view: str, day: str) -> tuple:
    """(start, end) of the days drawn: a month by whole weeks (Monday to Sunday), a week, a day."""
    d = _d(day)
    if view == "day":
        return d.isoformat(), d.isoformat()
    if view == "week":
        first = d - timedelta(days=d.weekday())
        return first.isoformat(), (first + timedelta(days=6)).isoformat()
    first = d.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return (first - timedelta(days=first.weekday())).isoformat(), (last + timedelta(days=6 - last.weekday())).isoformat()


def step(view: str, day: str, sign: int) -> str:
    d = _d(day)
    if view == "day":
        return (d + timedelta(days=sign)).isoformat()
    if view == "week":
        return (d + timedelta(days=7 * sign)).isoformat()
    first = d.replace(day=1)
    return (first - timedelta(days=1)).replace(day=1).isoformat() if sign < 0 else (first + timedelta(days=32)).replace(day=1).isoformat()


def by_day(found: List[dict], start: str, end: str) -> Dict[str, List[dict]]:
    days: Dict[str, List[dict]] = {}
    d = _d(start)
    while d <= _d(end):
        days[d.isoformat()] = []
        d += timedelta(days=1)
    for e in found:
        if e["day"] in days:
            days[e["day"]].append(e)
    return days
