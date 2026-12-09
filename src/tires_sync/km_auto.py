"""«Заказы → Списание КМ → Расписание и отправка» (the owner 2026-12-07, stage 3 of plans km): the autorun of «Сформировать файл на
списание», the task and the Telegram after it, the reminders, the fields of the letter (kept only: no letter is sent, there is no code of
sending a letter).

The autorun (tick, from the hourly `orders-tick`): each schedule switched on (a day of the week and a time, Moscow) runs once on its day,
at the first tick at or after its time: the WHOLE queue «К списанию» (the orders taken out of it never: km_queue; the orders of a file
«не отправлен» never — the review of 2026-12-07, km_files.pending_ids; none left — no file, no task) goes into one file
«На списание» as the button of stage 2 makes it (km_files.make_ours, the author «авто»). An empty queue: no file. One run a schedule and a
day (km_run: the slot is claimed before the file is made, so two ticks never make two files; a run that failed gives its slot back).

After the file (the switch «Прислать файл: задача + Telegram», on): a task to the owner's login (order_notify.get_owner_login) and the text
in Telegram through order_notify.tell_people (the chat of the owner; while Telegram takes only the critical news, the owner's bell). There
is no sending of a document in Telegram in the panel: the text gives the link to the file in the panel (public_base / TIRES_PUBLIC_BASE),
else the name of the section.

The reminders (a task + Telegram, between REMIND_FROM and REMIND_TO o'clock): our file not sent for N1 days, a file of MIM loaded and its
answer not sent for N2 days, orders waiting in «К списанию» longer than N3 days (one summary, not an order each). One open task an event
(km_remind); a task closed by a person while the cause stays is set again on another day, never twice a day. The cause gone (the file
sent, the orders marked, the switch off): the open task is closed by itself («система»)."""
from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional

from . import connections, km_files, km_queue, store

KIND = "km_auto"                            # the settings of the section (connections config, owner 0)
AUTHOR = km_files.AUTO                      # the author of a file the schedule made (km_files.history: «как» — «авто»)
SYSTEM = "система"
WEEKDAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
LAST_TICK = "23:07"                         # the timer of orders-tick runs every hour at :07: a later time would never run that day
SCHEDULES_MAX = 20
DAYS_MAX = 90
REMIND_FROM, REMIND_TO = 9, 21              # the reminders only in the day (Moscow): never a Telegram at night
TASK_HOURS = 2
VARS = ("{дата}", "{вид_файла}", "{шт_списать}", "{шт_не_списывать}", "{комментарий}")
MAIL_MAX, SUBJECT_MAX, BODY_MAX = 120, 200, 3000
DEFAULTS = {"mail_auto": False, "send_file": True, "remind_unsent": True, "unsent_days": 1, "remind_answer": True, "answer_days": 2, "remind_old": True,
            "old_days": km_queue.OLD_DAYS, "mail_to": "", "mail_cc": "", "mail_subject": "Списание КМ — {дата}",
            "mail_body": "Добрый день!\nВо вложении {вид_файла} от {дата}: списать {шт_списать} шт, не списывать {шт_не_списывать} шт.\n{комментарий}"}
SWITCHES = ("send_file", "remind_unsent", "remind_answer", "remind_old", "mail_auto")   # mail_auto: the file of a schedule goes by letter (2026-12-09)
LIMITS = ("unsent_days", "answer_days", "old_days")
ACTION_SCHEDULE = "orders_km_schedule"
ACTION_AUTO = "orders_km_auto"
ACTION_COLUMNS = "orders_km_columns"
ACTION_BRANDS = "orders_km_brands"
SECTION = "/orders/km"
GONE, REPLACED = "причина ушла: закрыто само", "заменено напоминанием"
log = logging.getLogger("tires_sync.km_auto")


class AutoError(ValueError):
    """A refused setting; the text is for the person."""


# ---- the settings -----------------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    got = connections.get_config(conn, KIND, 0)
    out = dict(DEFAULTS)
    for k in SWITCHES:
        if isinstance(got.get(k), bool):
            out[k] = got[k]
    for k in LIMITS:
        if isinstance(got.get(k), int) and not isinstance(got.get(k), bool) and 1 <= got[k] <= DAYS_MAX:
            out[k] = got[k]
    for k in ("mail_to", "mail_cc", "mail_subject", "mail_body"):
        if isinstance(got.get(k), str):
            out[k] = got[k]
    out["columns"] = km_files.columns_of(got.get("columns") if isinstance(got.get("columns"), list) else None)
    brands = got.get("brands") if isinstance(got.get("brands"), dict) else {}
    out["brands"] = {str(k): str(v) for k, v in brands.items() if isinstance(k, str) and isinstance(v, str)}
    return out


BRANDS_MAX = 200


def brands_text(conn) -> str:
    return "\n".join("%s = %s" % (k, v) for k, v in sorted(settings(conn)["brands"].items()))


def save_brands(conn, text: str, now: str, author: str) -> Dict[str, str]:
    """«Написания брендов» (the owner 2026-12-09): a line «как в файле MIM = как в панели» each (Кумхо = Kumho); the case and the spaces
    do not count. Added to the built-in ones (km_files.BRANDS); an empty text — only those."""
    out: Dict[str, str] = {}
    for number, line in enumerate(str(text or "").replace("\r\n", "\n").split("\n"), start=1):
        if not line.strip():
            continue
        left, sep, right = line.partition("=")
        left, right = " ".join(left.lower().split()), " ".join(right.lower().split())
        if not sep or not left or not right or " " in right or len(left) > 40 or len(right) > 40:
            raise AutoError("Строка %d: нужно «как в файле = бренд одним словом», например «Кумхо = Kumho»." % number)
        out[left] = right
    if len(out) > BRANDS_MAX:
        raise AutoError("Не больше %d написаний." % BRANDS_MAX)
    before = settings(conn)["brands"]
    if out != before:
        connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0), "brands": out}, now, author)
        _audit(conn, now, author, ACTION_BRANDS, {"from": len(before), "to": len(out), "added": sorted(set(out) - set(before))[:20]})
        conn.commit()
    return out


def save_columns(conn, form, now: str, author: str) -> List[str]:
    """«Колонки файла на списание» (the owner 2026-12-09): the ticked columns in the order typed next to them (a tie or an empty order —
    as listed); none ticked is refused. Used by «Сформировать файл» and by the schedule alike."""
    picked = []
    for index, (k, *_rest) in enumerate(km_files.COLUMNS):
        if str(form.get("col_" + k) or "") not in ("1", "on", "yes"):
            continue
        order = str(form.get("ord_" + k) or "").strip()
        picked.append((int(order) if order.isascii() and order.isdigit() and len(order) <= 3 else 999, index, k))
    if not picked:
        raise AutoError("Отметьте хотя бы одну колонку.")
    columns = [k for _o, _i, k in sorted(picked)]
    before = settings(conn)["columns"]
    if columns != before:
        connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0), "columns": columns}, now, author)
        _audit(conn, now, author, ACTION_COLUMNS, {"from": [km_files.COL[k][1] for k in before], "to": [km_files.COL[k][1] for k in columns]})
        conn.commit()
    return columns


def save_settings(conn, form: dict, now: str, author: str) -> dict:
    """The switches and the limits of «Автозапуски» (a switch not in the form is off, as a checkbox)."""
    out = settings(conn)
    for k in SWITCHES:
        out[k] = str(form.get(k) or "") in ("1", "on", "yes")
    for k in LIMITS:
        value = str(form.get(k) or "").strip()
        if not (value.isascii() and value.isdigit() and 1 <= int(value) <= DAYS_MAX):
            raise AutoError("Дни напоминаний: целое число от 1 до %d." % DAYS_MAX)
        out[k] = int(value)
    connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0), **{k: out[k] for k in SWITCHES + LIMITS}}, now, author)
    conn.commit()
    return out


def _mail(value: str, need: bool) -> str:
    value = " ".join(str(value or "").split())[:MAIL_MAX + 1]
    if not value:
        return ""
    if len(value) > MAIL_MAX or not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+", value):
        raise AutoError("Почта «%s» не похожа на адрес почты." % value[:40] if need else "Копия: «%s» не похожа на адрес почты." % value[:40])
    return value


def save_mail(conn, form: dict, now: str, author: str) -> dict:
    """«Почта и шаблон письма»: kept; the letter goes only by «Отправить файл письмом» of a file (supplier_mail, 2026-12-08)."""
    out = settings(conn)
    if "mail_to" in form:                     # the old fields; since 2026-12-09 the recipients are chosen in «Подключения → Почта»
        out["mail_to"] = _mail(form.get("mail_to"), True)
    if "mail_cc" in form:
        out["mail_cc"] = _mail(form.get("mail_cc"), False)
    out["mail_subject"] = " ".join(str(form.get("mail_subject") or "").split())[:SUBJECT_MAX]
    out["mail_body"] = str(form.get("mail_body") or "").replace("\r\n", "\n").strip()[:BODY_MAX]
    connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0),
                                           **{k: out[k] for k in ("mail_to", "mail_cc", "mail_subject", "mail_body")}}, now, author)
    conn.commit()
    return out


def values_of(f: Optional[dict]) -> Dict[str, str]:
    """The variables of the letter on a file (km_files.get_file)."""
    if not f:
        return {}
    ours = f["kind"] == km_files.OURS
    day = km_files._ru(f["created_at"] if ours else (f["file_day"] or f["created_at"]))
    comment = "" if ours or not f["foreign_pcs"] else "Не заказ интернет-магазина: %d шт — разбираемся." % f["foreign_pcs"]
    return {"{дата}": day, "{вид_файла}": "файл на списание" if ours else "ответ на файл MIM", "{шт_списать}": str(f["write_off"]),
            "{шт_не_списывать}": str(f["keep"]), "{комментарий}": comment}


def fill(text: str, values: Dict[str, str]) -> str:
    """The variables put in their places (replace: no format of a text the person wrote); an unknown «{…}» stays as written."""
    for k, v in values.items():
        text = text.replace(k, v)
    return text


def last_file(conn) -> Optional[dict]:
    return next((f for f in km_files.list_files(conn, limit=50) if f["status"] not in (km_files.DRAFT, km_files.DELETED)), None)


def preview(conn) -> Optional[dict]:
    f = last_file(conn)
    if not f:
        return None
    s, values = settings(conn), values_of(f)
    return {"file": f, "subject": fill(s["mail_subject"], values), "body": fill(s["mail_body"], values)}


# ---- the schedules ----------------------------------------------------------------------------------------------------------------------

def schedules(conn) -> List[dict]:
    rows = conn.execute("SELECT id, weekday, at, active, created_at, created_by FROM km_schedule ORDER BY weekday, at, id").fetchall()
    return [dict(zip(("id", "weekday", "at", "active", "created_at", "created_by"), r), day_name=WEEKDAYS[r[1]]) for r in rows]


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    import json
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, action, json.dumps(detail, ensure_ascii=False)))


def add_schedule(conn, weekday, at, now: str, author: str) -> int:
    day = str(weekday or "").strip()
    if not (day.isascii() and day.isdigit() and 0 <= int(day) <= 6):
        raise AutoError("Выберите день недели.")
    at = str(at or "").strip()
    if not TIME.match(at):
        raise AutoError("Время — ЧЧ:ММ, например 10:00.")
    if at > LAST_TICK:
        raise AutoError("Таймер панели работает раз в час в :07 — выберите время до %s." % LAST_TICK)
    if conn.execute("SELECT COUNT(*) FROM km_schedule").fetchone()[0] >= SCHEDULES_MAX:
        raise AutoError("Расписаний не больше %d." % SCHEDULES_MAX)
    try:                                                                 # UNIQUE (weekday, at): two forms at once — one row
        sid = conn.execute("INSERT INTO km_schedule (weekday, at, active, created_at, created_by) VALUES (?,?,1,?,?)",
                           (int(day), at, now, author)).lastrowid
    except sqlite3.IntegrityError:
        conn.rollback()
        raise AutoError("Такое расписание уже есть: %s, %s." % (WEEKDAYS[int(day)], at))
    _audit(conn, now, author, ACTION_SCHEDULE, {"schedule": sid, "do": "add", "when": "%s %s" % (WEEKDAYS[int(day)], at)})
    conn.commit()
    return sid


def _schedule(conn, sid) -> dict:
    found = next((s for s in schedules(conn) if s["id"] == int(sid)), None)
    if not found:
        raise AutoError("Расписание не найдено.")
    return found


def toggle_schedule(conn, sid, now: str, author: str) -> bool:
    s = _schedule(conn, sid)
    conn.execute("UPDATE km_schedule SET active = ? WHERE id = ?", (0 if s["active"] else 1, s["id"]))
    _audit(conn, now, author, ACTION_SCHEDULE, {"schedule": s["id"], "do": "off" if s["active"] else "on",
                                                 "when": "%s %s" % (s["day_name"], s["at"])})
    conn.commit()
    return not s["active"]


def delete_schedule(conn, sid, now: str, author: str) -> None:
    s = _schedule(conn, sid)
    conn.execute("DELETE FROM km_schedule WHERE id = ?", (s["id"],))
    _audit(conn, now, author, ACTION_SCHEDULE, {"schedule": s["id"], "do": "delete", "when": "%s %s" % (s["day_name"], s["at"])})
    conn.commit()


def _ran(conn, sid: int, day: str) -> bool:
    return conn.execute("SELECT 1 FROM km_run WHERE schedule_id = ? AND day = ?", (sid, day)).fetchone() is not None


def next_run(conn, now: datetime) -> Optional[datetime]:
    """The nearest slot of a schedule switched on not run yet (today's past time not run: the next tick, so «now»)."""
    best = None
    for s in schedules(conn):
        if not s["active"]:
            continue
        hh, mm = (int(x) for x in s["at"].split(":"))
        for ahead in range(0, 8):
            day = now.date() + timedelta(days=ahead)
            if day.weekday() != s["weekday"]:
                continue
            at = datetime(day.year, day.month, day.day, hh, mm)
            if ahead == 0 and _ran(conn, s["id"], day.isoformat()):
                continue
            at = max(at, now) if ahead == 0 else at
            best = at if best is None or at < best else best
            break
    return best


def when_text(at: Optional[datetime]) -> str:
    return "%s %s, %s" % (WEEKDAYS[at.weekday()], at.strftime("%d.%m"), at.strftime("%H:%M")) if at else ""


# ---- the links and the tasks ------------------------------------------------------------------------------------------------------------

def link(conn, path: str) -> str:
    base = (os.environ.get("TIRES_PUBLIC_BASE") or store.get_state(conn, "public_base") or "").strip().rstrip("/")
    return base + path if base.startswith("https://") else "панель → Заказы → Списание КМ"


def _owner(conn) -> str:
    from . import order_notify
    return order_notify.get_owner_login(conn)


def _task(conn, title: str, note: str, now: datetime) -> int:
    from . import tasks
    owner = _owner(conn)
    stamp = now.isoformat(timespec="seconds")
    return tasks.add(conn, kind="other", title=title, due_at=(now + timedelta(hours=TASK_HOURS)).strftime("%Y-%m-%dT%H:%M"), note=note,
                     now=stamp, author=SYSTEM, assignee=owner, owner_login=owner, commit=False)


def _open(conn, task_id) -> bool:
    if not task_id:
        return False
    row = conn.execute("SELECT done_at, cancelled_at FROM callback_task WHERE id = ?", (task_id,)).fetchone()
    return bool(row) and row[0] is None and row[1] is None


def _close(conn, task_id, now: datetime, why: str = GONE) -> None:
    """The task closed by itself; a failure is logged and stops nothing (the review of 2026-12-07)."""
    from . import tasks
    try:
        if _open(conn, task_id):
            tasks.close(conn, task_id, "done", now.isoformat(timespec="seconds"), SYSTEM, result=why)
    except Exception:                                                    # noqa: BLE001
        conn.rollback()
        log.exception("the task %s of «Списание КМ» was not closed", task_id)


def _tell(conn, tell, text: str, path: str) -> None:
    """The Telegram of one event; its failure stops nothing."""
    if not tell:
        return
    try:
        tell([_owner(conn)], "Tires Sync, Списание КМ: %s\n%s" % (text, link(conn, path)))
    except Exception:                                                    # noqa: BLE001
        log.exception("the Telegram of «Списание КМ» was not sent")


def _sync(conn, event: str, cause: bool, now: datetime, title: str, text: str, tell, path: str, out: list, why: str = GONE) -> None:
    """One event of a reminder: the cause there — a task and the Telegram (none while its task is open; a task a person closed — again
    on another day); the cause gone — its open task closed by itself (`why`). Never raises: one event's failure stops no other."""
    try:
        row = conn.execute("SELECT task_id, told_day FROM km_remind WHERE event = ?", (event,)).fetchone()
        today = now.date().isoformat()
        if not cause:
            if row:
                _close(conn, row[0], now, why)
                conn.execute("DELETE FROM km_remind WHERE event = ?", (event,))
                conn.commit()
            return
        if row and (_open(conn, row[0]) or row[1] >= today):
            return
        if not REMIND_FROM <= now.hour < REMIND_TO:
            return
        task_id = _task(conn, title, "%s\n%s" % (text, path), now)
        conn.execute("INSERT INTO km_remind (event, task_id, told_day) VALUES (?,?,?) ON CONFLICT(event) DO UPDATE SET task_id = excluded.task_id,"
                     " told_day = excluded.told_day", (event, task_id, today))
        conn.commit()
    except Exception:                                                    # noqa: BLE001
        conn.rollback()
        log.exception("the reminder %s of «Списание КМ» failed", event)
        return
    out.append(event)
    _tell(conn, tell, text, path)


def _age_days(stamp: str, now: datetime) -> float:
    try:
        return (now - datetime.fromisoformat(str(stamp)[:19])).total_seconds() / 86400
    except ValueError:
        return 0.0


# ---- the tick ---------------------------------------------------------------------------------------------------------------------------

def _run_one(conn, sid: int, today, stamp: str) -> Optional[int]:
    """One slot in one saving (the review of 2026-12-07): the slot (km_run, its key — one run a schedule and a day: a second tick finds it
    taken) and the file go together; a failure or a process killed in between leaves neither, so the next tick makes the file."""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("INSERT OR IGNORE INTO km_run (schedule_id, day, at, file_id) VALUES (?,?,?,NULL)",
                        (sid, today.isoformat(), stamp)).rowcount != 1:
            conn.rollback()
            return None
        pending = km_files.pending_ids(conn)                           # already in a file not sent: that file goes first
        ids = [r["id"] for r in km_queue.queue(conn, today) if r["id"] not in pending]
        if not ids:
            _audit(conn, stamp, AUTHOR, ACTION_AUTO, {"schedule": sid, "file": None, "orders": 0, "pending": len(pending)})
            conn.commit()
            return None
        file_id = km_files.make_ours(conn, ids, today, stamp, AUTHOR, commit=False)
        conn.execute("UPDATE km_run SET file_id = ? WHERE schedule_id = ? AND day = ?", (file_id, sid, today.isoformat()))
        no = conn.execute("SELECT no FROM km_file WHERE id = ?", (file_id,)).fetchone()[0]
        _audit(conn, stamp, AUTHOR, ACTION_AUTO, {"schedule": sid, "file": file_id, "no": no, "orders": len(ids)})
        conn.commit()
        return file_id
    except BaseException:
        conn.rollback()
        raise


FAIL = "fail"                               # km_remind: the schedule could not make its file (one task, a day at most)


def run_schedules(conn, now: datetime, tell=None, box=None) -> List[int]:
    """The slots due now (their day, their time passed, not run): a file of the whole queue each; the ids of the files made. With
    «Отправлять файл письмом сам» (mail_auto, off by default) the file goes by letter from the box and to the recipients of the defaults
    of «Списание КМ» (supplier_mail.send_km_file → «Отправил»); a letter that did not go leaves the usual task."""
    made: List[int] = []
    today = now.date()
    for s in schedules(conn):
        hh, mm = (int(x) for x in s["at"].split(":"))
        if not s["active"] or today.weekday() != s["weekday"] or (now.hour, now.minute) < (hh, mm):
            continue
        if _ran(conn, s["id"], today.isoformat()):
            continue
        try:
            file_id = _run_one(conn, s["id"], today, now.isoformat(timespec="seconds"))
        except Exception as err:                                         # noqa: BLE001 — the slot stays free: the next tick tries again
            log.exception("the schedule %s of «Списание КМ» made no file", s["id"])
            _sync(conn, FAIL, True, now, "Списание КМ: автозапуск не смог сформировать файл",
                  "автозапуск %s %s не смог сформировать файл на списание (%s). Панель попробует снова в следующий час; "
                  "можно сформировать кнопкой во вкладке «К списанию»." % (s["day_name"], s["at"], type(err).__name__), tell,
                  "%s?tab=queue" % SECTION, [])
            continue
        _sync(conn, FAIL, False, now, "", "", None, "", [])
        if file_id is None:
            continue
        made.append(file_id)
        if settings(conn)["mail_auto"]:
            state, why = _mail_file(conn, box, file_id, now)
            if state == "done":
                continue
            path = "%s/files/%d" % (SECTION, file_id)
            if state == "unmarked":                                      # the letter went: never ask to send the file again
                _tell(conn, tell, "файл на списание ушёл письмом, но «Отправил» не поставлено (%s). Откройте файл и нажмите «Отправил»; "
                                  "повторно файл не отправляйте." % why, path)
                continue
            _tell(conn, tell, "файл на списание по расписанию НЕ ушёл письмом: %s" % why, path)
        if settings(conn)["send_file"]:
            f = km_files.get_file(conn, file_id)
            text = "сформирован файл на списание (%d зак., %d шт). Скачайте, отправьте менеджеру MIM и нажмите «Отправил»." % (
                len(f["orders"]), f["pieces"])
            path = "%s/files/%d" % (SECTION, file_id)
            try:
                task_id = _task(conn, "Списание КМ: отправить файл на списание от %s менеджеру MIM" % km_files._ru(f["created_at"]),
                                "%s\n%s" % (text, path), now)
                conn.execute("INSERT OR REPLACE INTO km_remind (event, task_id, told_day) VALUES (?,?,?)",
                             ("made:%d" % file_id, task_id, today.isoformat()))
                conn.commit()
            except Exception:                                            # noqa: BLE001 — the file is made; the Telegram still goes
                conn.rollback()
                log.exception("the task of the file %s of «Списание КМ» was not set", file_id)
            _tell(conn, tell, text, path)
    return made


def remind(conn, now: datetime, tell=None) -> List[str]:
    """The three reminders by the limits of the settings; the tasks whose cause went are closed by themselves."""
    s, out = settings(conn), []
    files = km_files.list_files(conn, limit=500)
    unsent = {f["id"]: f for f in files if f["kind"] == km_files.OURS and f["status"] == km_files.NEW}
    waiting = {f["id"]: f for f in files if f["kind"] == km_files.ANSWER and f["status"] in (km_files.NEW, km_files.DRAFT)
               and not f["summary"].get("replaced_by")}                 # corrected by hand and sent: nothing to remind
    events = {r[0] for r in conn.execute("SELECT event FROM km_remind")}
    for event in sorted(events):                                         # the task after a file of the schedule: until it is sent
        if event.startswith("made:"):
            fid = int(event.split(":")[1])
            if fid not in unsent or "unsent:%d" % fid in events:
                _sync(conn, event, False, now, "", "", None, "", out, why=GONE if fid not in unsent else REPLACED)
    for fid, f in sorted(unsent.items()):
        cause = s["remind_unsent"] and _age_days(f["created_at"], now) >= s["unsent_days"]
        if cause:
            made = conn.execute("SELECT task_id FROM km_remind WHERE event = ?", ("made:%d" % fid,)).fetchone()
            if made and REMIND_FROM <= now.hour < REMIND_TO:              # one task a file: the reminder takes the place of the first
                _sync(conn, "made:%d" % fid, False, now, "", "", None, "", out, why=REPLACED)
        text = "файл на списание от %s не отправлен уже %d %s." % (km_files._ru(f["created_at"]), s["unsent_days"], _days(s["unsent_days"]))
        _sync(conn, "unsent:%d" % fid, cause, now, "Списание КМ: файл на списание от %s не отправлен" % km_files._ru(f["created_at"]), text, tell,
              "%s/files/%d" % (SECTION, fid), out)
    for fid, f in sorted(waiting.items()):
        cause = s["remind_answer"] and _age_days(f["created_at"], now) >= s["answer_days"]
        day = km_files._ru(f["file_day"] or f["created_at"])
        _sync(conn, "answer:%d" % fid, cause, now, "Списание КМ: ответ на файл MIM от %s не отправлен" % day,
              "файл MIM от %s загружен, ответ не отправлен уже %d %s." % (day, s["answer_days"], _days(s["answer_days"])), tell,
              "%s/files/%d" % (SECTION, fid), out)
    for event in sorted(events):                                         # the files sent (or gone) since
        kind, _, fid = event.partition(":")
        if kind == "unsent" and int(fid) not in unsent or kind == "answer" and int(fid) not in waiting:
            _sync(conn, event, False, now, "", "", None, "", out)
    old = [r for r in km_queue.queue(conn, now.date()) if r["days"] is not None and r["days"] > s["old_days"]] if s["remind_old"] else []
    n = len(old)
    _sync(conn, "old", bool(old), now, "Списание КМ: %d %s списания дольше %d дней" % (n, _plural(n), s["old_days"]),
          "%d %s списания дольше %d дней." % (n, _plural(n), s["old_days"]), tell, "%s?tab=queue" % SECTION, out)
    return out


def _days(n: int) -> str:
    return "день" if n % 10 == 1 and n % 100 != 11 else ("дня" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "дней")


def _plural(n: int) -> str:
    return "заказ ждёт" if n % 10 == 1 and n % 100 != 11 else ("заказа ждут" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "заказов ждут")


def _mail_file(conn, box, file_id: int, now: datetime):
    """The letter of a file of a schedule, never an exception: ("done", "") — sent and «Отправил»; ("unmarked", why) — the letter WENT
    but the mark did not (the person presses «Отправил», never sends again); ("failed", why) — no letter went."""
    from . import supplier_mail
    try:
        got = supplier_mail.send_km_file(conn, box, file_id, now.isoformat(timespec="seconds"), AUTHOR, auto=True)
    except supplier_mail.MailError as err:
        text = str(err)
        return ("unmarked" if text.startswith("Письмо УШЛО") else "failed"), text
    except Exception as err:                                         # noqa: BLE001 — the file stays; the task tells the person
        conn.rollback()
        log.exception("the letter of the file %s of «Списание КМ» failed", file_id)
        went = conn.execute("SELECT 1 FROM supplier_mail WHERE km_file_id = ? AND status = 'sent'", (file_id,)).fetchone()
        return ("unmarked" if went else "failed"), type(err).__name__
    if not got["ok"]:
        return "failed", got["error"]
    return ("unmarked", got["mark_error"]) if got["mark_error"] else ("done", "")


def tick(conn, now: datetime, tell: Optional[Callable] = None, box=None) -> str:
    """The step of `orders-tick`: the schedules, then the reminders. `tell(logins, text)`: the Telegram (order_notify.tell_people);
    `box`: the secrets (the letter of a file, when «Отправлять файл письмом сам» is on)."""
    made = run_schedules(conn, now, tell, box)
    told = remind(conn, now, tell)
    return "Списание КМ: файлов по расписанию %d, напоминаний %d" % (len(made), len(told))


# ---- «Обзор» -----------------------------------------------------------------------------------------------------------------------------

def overview(conn, now: datetime) -> dict:
    """The cards «Следующий автозапуск», «Последняя отправка» and the lines «что сделать» of the files."""
    files = km_files.list_files(conn, limit=200)
    sent = sorted((f for f in files if f["status"] == km_files.SENT), key=lambda f: f["sent_at"], reverse=True)
    return {"next": when_text(next_run(conn, now)), "last": sent[0] if sent else None,
            "unsent": [f for f in files if f["kind"] == km_files.OURS and f["status"] == km_files.NEW],
            "waiting": [f for f in files if f["kind"] == km_files.ANSWER and f["status"] in (km_files.NEW, km_files.DRAFT)
                        and not f["summary"].get("replaced_by")]}
