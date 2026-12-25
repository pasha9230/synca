"""«Тик-Так» (the owner 2026-12-04/08): the administrator's own automations «Когда → Если → Сделать».

Когда (one event): the order entered a stage; it is on a stage N hours; a field changed; a date of a field came (± days, at a time); the client
wrote in the order's Avito chat; the client has not answered N hours; a payment (a prepayment ticked, «Получено на карту»); every day at ЧЧ:ММ.
Если (all together): the funnel, the stage, the channel, the point, the Avito account, a tag there / not there, the sum, an own field, a chat /
a phone / a № MIM there or not.
Сделать (one to MAX_ACTIONS, in order): move to a stage; a tag on / off; a task; a template of «Шаблоны сообщений» to the client (the order's
Avito chat, through order_autosend: one send mark, retries, a task when it did not go) or to the manager of the point (VK); the bell or
Telegram; fill a field. An action that fails never stops the others (the owner: an unsent message stops nothing).

Rules of safety: a new automation is off; only what happens after it is switched on is acted on (enabled_at); one firing per automation,
order and occasion (tiktak_log UNIQUE); at most `per_order` firings per order and `per_day` a day; never more than LOOP_HOUR firings on
one order within an hour (a loop of automations moving it back and forth); never more than MAX_PER_RUN in one run. The built-in rules
and messages of the panel are not touched here. Run every minute (cli, before the auto messages go)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import orders, store
from .orders import OrderError

log = logging.getLogger("tires_sync.tiktak")

TRIGGERS = {"enter": "Заказ вошёл в этап", "stale": "Заказ на этапе N часов", "field": "Изменилось поле", "date": "Наступила дата из поля",
            "client_msg": "Клиент написал", "no_answer": "Клиент не отвечает N часов", "payment": "Оплата по заказу",
            "daily": "Каждый день в ЧЧ:ММ"}
ACTIONS = {"move": "Перевести на этап", "tag_add": "Поставить тег", "tag_remove": "Снять тег", "task": "Создать задачу",
           "message": "Отправить шаблон сообщения", "notify": "Уведомить", "set_field": "Заполнить поле", "supplier_mail": "Письмо поставщику",
           "staff_message": "Сообщение сотруднику"}
CONDS = ("pipelines", "stages", "channels", "points", "accounts", "tag_has", "tag_not", "sum_min", "sum_max", "field", "chat", "phone", "mim")
STATUS_NAMES = {"running": "выполняется", "done": "выполнено", "partial": "выполнено частично", "error": "ошибка", "skipped": "пропущено"}
STD_FIELDS = {"point_id": "Точка", "delivery_date": "Дата доставки", "reserve_until": "Крайняя дата резерва", "client_phone": "Телефон",
              "client_name": "Клиент", "responsible": "Ответственный", "webmim_number": "Номер заказа WebMIM", "tags": "Теги",
              "comment": "Комментарий", "cancel_reason": "Причина отмены", "prepay": "Предоплата"}
DATE_FIELDS = {"delivery_date": "Дата доставки", "reserve_until": "Крайняя дата резерва"}
SET_FIELDS = {"responsible": "Ответственный", "comment": "Комментарий (дописать строку)", "reserve_until": "Крайняя дата резерва (через N дней)"}
NOTIFY_TO = {"responsible": "ответственному заказа", "office": "всем администраторам и менеджерам офиса"}
TASK_TO = {"responsible": "ответственному заказа", "owner": "администратору"}
NO_MOVE = ("return_agree", "return_given")          # as order_rules: «На возврат» is the return's own (the 7th day, by hand)
MAX_ACTIONS, MAX_NAME, MAX_TEXT, MAX_TAG = 5, 80, 1000, 30
MAX_HOURS = 24 * 90
LOOP_HOUR = 10                                      # firings on one order within an hour: more is a loop, stopped
LOOP_DAY = 30                                       # firings of all automations on one order a day: more is a loop, stopped
EVENT_TRIGGERS = ("client_msg", "field", "payment")  # their cursor moves on as they are looked at: always done whole, never cut by MAX_PER_RUN
MAX_PER_RUN = 300
CATCH_UP = timedelta(days=1)                        # a moment missed while the system did not run is acted on this long after it
DAILY_LATE = timedelta(hours=1)                     # «каждый день в ЧЧ:ММ»: not later than this (an order that fits within it still gets it)
EVENT = "autosend"                                  # the kind of its records in the order's journal: hidden from a point (order_autosend.for_office)
PRESETS_KEY = "tiktak_presets"
MAIL_HOURS_KEY = "tiktak_mail_hours"               # app_state "<from>-<to>": the hours (Moscow) the letters to the supplier go (the owner 2026-12-10)
MAIL_HOURS = (9, 20)
STAFF_TO = {"responsible": "ответственному заказа"}
AUTHOR = "Тик-Так «%s»"
FIELDS = ("id, name, enabled, trigger, conds, actions, hours_from, hours_to, per_order, per_day, enabled_at, cursor, ran_at, preset, deleted, "
          "created_at, created_by, updated_at, updated_by")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
Telegram = Callable[[List[str], str], str]
VkSend = Callable[..., int]
Mail = Callable[[str, dict], dict]                  # (template key of «Письма поставщику», the order) -> supplier_mail.send_supplier_mail


class TikTakError(ValueError):
    """A refused change; the text is for the person."""


# ---- reading -------------------------------------------------------------------------------------------------------------------------

def _row(row) -> dict:
    item = dict(zip([f.strip() for f in FIELDS.split(",")], row))
    for key, default in (("trigger", {}), ("conds", {}), ("actions", [])):
        try:
            value = json.loads(item[key] or "")
        except (TypeError, ValueError):
            value = default
        item[key] = value if isinstance(value, type(default)) else default
    item["enabled"] = bool(item["enabled"])
    return item


def get(conn, auto_id) -> dict:
    row = conn.execute("SELECT %s FROM tiktak WHERE id = ? AND deleted = 0" % FIELDS, (auto_id,)).fetchone()
    if row is None:
        raise TikTakError("Такого автодействия нет.")
    return _row(row)


def listing(conn, with_off: bool = True) -> List[dict]:
    rows = [_row(r) for r in conn.execute("SELECT %s FROM tiktak WHERE deleted = 0 ORDER BY id" % FIELDS)]
    return [r for r in rows if with_off or r["enabled"]]


def _dt(text) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(text)[:19])
    except (TypeError, ValueError):
        return None


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _shown(text: str) -> str:
    text = str(text or "")
    return "%s.%s.%s %s" % (text[8:10], text[5:7], text[0:4], text[11:16]) if len(text) >= 16 else text


# ---- checking what the administrator typed ------------------------------------------------------------------------------------------

def _int(value, low: int, high: int, what: str, default: Optional[int] = None) -> int:
    text = str(value if value is not None else "").strip()
    if not text and default is not None:
        return default
    try:
        number = int(text)
    except ValueError:
        raise TikTakError("%s: целое число от %d до %d." % (what, low, high))
    if not low <= number <= high:
        raise TikTakError("%s: от %d до %d." % (what, low, high))
    return number


def _ids(conn, values, table: str, what: str) -> List[int]:
    out = []
    for value in values or []:
        text = str(value).strip()
        if not text:
            continue
        if not (text.isascii() and text.isdigit()) or conn.execute("SELECT 1 FROM %s WHERE id = ?" % table, (int(text),)).fetchone() is None:
            raise TikTakError("%s: выбрано то, чего нет." % what)
        if int(text) not in out:
            out.append(int(text))
    return out


def _field_key(conn, key, allowed: Dict[str, str], cf_kinds=None) -> str:
    """A field of an order: «std:<column>» of `allowed`, or «cf:<id>» of an own field of the order (of `cf_kinds`, any when None)."""
    key = str(key or "").strip()
    if key.startswith("std:") and key[4:] in allowed:
        return key
    if key.startswith("cf:") and key[3:].isascii() and key[3:].isdigit():
        from . import custom_fields
        try:
            field = custom_fields.get_field(conn, int(key[3:]))
        except Exception:                                          # noqa: BLE001 - its own error type: one answer for the person
            field = None
        if field and field["entity"] == "order" and (cf_kinds is None or field["kind"] in cf_kinds):
            return key
    raise TikTakError("Выберите поле.")


def _tag(value, what: str) -> str:
    tag = " ".join(str(value or "").split())
    if not 1 <= len(tag) <= MAX_TAG or "," in tag:
        raise TikTakError("%s: от 1 до %d знаков, без запятых." % (what, MAX_TAG))
    return tag


def _text(value, what: str, limit: int = MAX_TEXT) -> str:
    text = str(value or "").replace("\r", "").strip()
    if not 1 <= len(text) <= limit:
        raise TikTakError("%s: от 1 до %d знаков." % (what, limit))
    return text


def _login(conn, value, what: str) -> str:
    from . import users
    login = str(value or "").strip()
    staff = {u["login"] for u in users.list_users(conn) if u["active"] and u["role"] not in ("client", "point")}
    if login not in staff:
        raise TikTakError("%s: выберите сотрудника офиса." % what)
    return login


def check_trigger(conn, raw: dict) -> dict:
    kind = str(raw.get("kind") or "")
    if kind not in TRIGGERS:
        raise TikTakError("«Когда»: выберите событие.")
    out = {"kind": kind}
    if kind in ("enter", "stale"):
        out["stages"] = _ids(conn, raw.get("stages"), "order_stage", "Этап")
    if kind in ("stale", "no_answer"):
        out["hours"] = _int(raw.get("hours"), 1, MAX_HOURS, "Сколько часов")
    if kind == "field":
        out["field"] = _field_key(conn, raw.get("field"), STD_FIELDS)
        out["value"] = " ".join(str(raw.get("value") or "").split())[:200]
    if kind == "date":
        out["field"] = _field_key(conn, raw.get("field"), DATE_FIELDS, ("date",))
        out["days"] = _int(raw.get("days"), -60, 60, "Сдвиг в днях", 0)
    if kind in ("date", "daily"):
        at = str(raw.get("time") or "").strip()
        if not _TIME.match(at):
            raise TikTakError("Время: ЧЧ:ММ, например 10:00.")
        out["time"] = at
    if kind == "daily":
        days = sorted({int(d) for d in raw.get("weekdays") or [] if str(d).isdigit() and 0 <= int(d) <= 6})
        out["weekdays"] = days or list(range(7))
    return out


def check_conds(conn, raw: dict) -> dict:
    out: dict = {}
    for key, table, what in (("pipelines", "order_pipeline", "Воронка"), ("stages", "order_stage", "Этап"), ("channels", "split_channel", "Канал"),
                             ("points", "point", "Точка"), ("accounts", "account", "Аккаунт Авито")):
        ids = _ids(conn, raw.get(key), table, what)
        if ids:
            out[key] = ids
    for key, what in (("tag_has", "Тег есть"), ("tag_not", "Тега нет")):
        if str(raw.get(key) or "").strip():
            out[key] = _tag(raw.get(key), what)
    for key, what in (("sum_min", "Сумма от"), ("sum_max", "Сумма до")):
        if str(raw.get(key) or "").strip():
            out[key] = _int(str(raw.get(key)).replace(" ", ""), 0, 100_000_000, what)
    field = raw.get("field") or {}
    if str(field.get("key") or "").strip():
        op = str(field.get("op") or "")
        if op not in ("eq", "empty", "filled"):
            raise TikTakError("Своё поле: выберите «равно», «пусто» или «заполнено».")
        out["field"] = {"key": _field_key(conn, field.get("key"), {}), "op": op,
                        "value": " ".join(str(field.get("value") or "").split())[:200] if op == "eq" else ""}
        if op == "eq" and not out["field"]["value"]:
            raise TikTakError("Своё поле: укажите значение.")
    for key in ("chat", "phone", "mim"):
        if str(raw.get(key) or "") in ("yes", "no"):
            out[key] = raw[key]
    return out


def check_action(conn, raw: dict) -> dict:
    kind = str(raw.get("kind") or "")
    if kind not in ACTIONS:
        raise TikTakError("«Сделать»: выберите действие.")
    out = {"kind": kind}
    if kind == "move":
        stage_id = _ids(conn, [raw.get("stage")], "order_stage", "Этап")
        if not stage_id:
            raise TikTakError("Перевести на этап: выберите этап.")
        stage = orders.get_stage(conn, stage_id[0])
        if stage.get("code") in NO_MOVE or stage.get("role") in NO_MOVE:
            raise TikTakError("Этап «%s» нельзя выбрать: на него переводит 7-й день на ОТХ или человек." % stage["name"])
        out["stage"] = stage_id[0]
    elif kind in ("tag_add", "tag_remove"):
        out["tag"] = _tag(raw.get("tag"), "Тег")
    elif kind == "task":
        from . import tasks
        task_kind = str(raw.get("task_kind") or "")
        if task_kind not in tasks.kind_choices(conn):
            raise TikTakError("Задача: выберите вид задачи.")
        to = str(raw.get("to") or "responsible")
        out.update(task_kind=task_kind, title=str(raw.get("title") or "").strip()[:200], hours=_int(raw.get("hours"), 0, MAX_HOURS, "Срок задачи, часов", 0),
                   to=to if to in TASK_TO else _login(conn, to, "Исполнитель"))
        if task_kind == "other" and not out["title"]:
            raise TikTakError("Задача «Другое»: напишите, что сделать.")
    elif kind == "message":
        from . import order_templates as templates
        try:
            template = templates.get_template(conn, int(str(raw.get("template") or "0")))
        except (OrderError, ValueError):
            raise TikTakError("Сообщение: выберите шаблон из «Шаблонов сообщений».")
        out["template"] = template["id"]
    elif kind == "notify":
        channel = str(raw.get("channel") or "bell")
        if channel not in ("bell", "telegram"):
            raise TikTakError("Уведомить: колокольчик или Telegram.")
        to = str(raw.get("to") or "responsible")
        out.update(channel=channel, to=to if to in NOTIFY_TO else _login(conn, to, "Кому уведомление"), text=_text(raw.get("text"), "Текст уведомления", 500))
    elif kind == "staff_message":
        from . import order_templates as templates
        try:
            out["template"] = templates.get_template(conn, int(str(raw.get("template") or "0")))["id"]
        except (OrderError, ValueError):
            raise TikTakError("Сообщение сотруднику: выберите шаблон из «Шаблонов сообщений».")
        to = str(raw.get("to") or "responsible")
        out["to"] = to if to in STAFF_TO else _login(conn, to, "Кому сообщение")
    elif kind == "supplier_mail":
        from . import supplier_mail
        key = str(raw.get("mail") or "")
        if not supplier_mail.is_order_template(conn, key):
            raise TikTakError("Письмо поставщику: выберите шаблон письма.")
        out["mail"] = key
    elif kind == "set_field":
        key = str(raw.get("field") or "")
        out["field"] = key if key.startswith("std:") and key[4:] in SET_FIELDS else _field_key(conn, key, {})
        value = str(raw.get("value") or "").strip()[:500]
        if out["field"] == "std:responsible":
            value = _login(conn, value, "Ответственный")
        elif out["field"] == "std:reserve_until":
            value = str(_int(value, 0, 60, "Резерв: через сколько дней"))
        elif out["field"] == "std:comment" and not value:
            raise TikTakError("Комментарий: напишите строку.")
        elif out["field"].startswith("cf:"):
            from . import custom_fields
            try:
                value = custom_fields.clean(custom_fields.get_field(conn, int(out["field"][3:])), value)
            except custom_fields.FieldError as err:
                raise TikTakError(str(err))
        out["value"] = value
    return out


def save(conn, auto_id, *, name, trigger: dict, conds: dict, actions: List[dict], hours_from=10, hours_to=20, per_order=3, per_day=100,
         now: str, who: str, preset: str = "") -> int:
    """A new automation (off) or a change of one. A change of a switched on one keeps it on, from now (what happened before is past)."""
    name = _text(name, "Название", MAX_NAME)
    trig = check_trigger(conn, trigger)
    cond = check_conds(conn, conds)
    acts = [check_action(conn, a) for a in actions if str((a or {}).get("kind") or "")]
    if not acts:
        raise TikTakError("«Сделать»: добавьте хотя бы одно действие.")
    if len(acts) > MAX_ACTIONS:
        raise TikTakError("Не больше %d действий в одном автодействии." % MAX_ACTIONS)
    start = _int(hours_from, 0, 23, "Сообщения клиенту с", 10)
    end = _int(hours_to, 1, 24, "Сообщения клиенту до", 20)
    if start >= end:
        raise TikTakError("Часы сообщений клиенту: «с» раньше, чем «до».")
    per_order = _int(per_order, 0, 1000, "Не больше раз на один заказ", 3)
    per_day = _int(per_day, 1, 5000, "Не больше раз в день", 100)
    data = (name, json.dumps(trig, ensure_ascii=False), json.dumps(cond, ensure_ascii=False), json.dumps(acts, ensure_ascii=False),
            start, end, per_order, per_day)
    if auto_id is None:
        auto_id = conn.execute("INSERT INTO tiktak (name, trigger, conds, actions, hours_from, hours_to, per_order, per_day, preset, created_at, "
                               "created_by, updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", data + (preset, now, who, now, who)).lastrowid
        store.write_audit(conn, now, who, "tiktak_add", {"id": auto_id, "name": name})
        return auto_id
    was = get(conn, auto_id)
    conn.execute("UPDATE tiktak SET name = ?, trigger = ?, conds = ?, actions = ?, hours_from = ?, hours_to = ?, per_order = ?, per_day = ?, "
                 "updated_at = ?, updated_by = ? WHERE id = ?", data + (now, who, auto_id))
    if was["enabled"]:
        _start(conn, get(conn, auto_id), now)
    store.write_audit(conn, now, who, "tiktak_update", {"id": auto_id, "name": name})
    return auto_id


def set_enabled(conn, auto_id, on: bool, now: str, who: str) -> bool:
    """Switched on: from now (enabled_at, the cursors and the values seen are taken now); False when it already was so. Commits."""
    item = get(conn, auto_id)
    if item["enabled"] == bool(on):
        return False
    conn.execute("UPDATE tiktak SET enabled = ?, updated_at = ?, updated_by = ? WHERE id = ?", (1 if on else 0, now, who, auto_id))
    if on:
        _start(conn, dict(item, enabled=True), now)
    store.write_audit(conn, now, who, "tiktak_switch", {"id": auto_id, "name": item["name"], "on": bool(on)})
    return True


def delete(conn, auto_id, now: str, who: str) -> None:
    item = get(conn, auto_id)
    conn.execute("UPDATE tiktak SET deleted = 1, enabled = 0, updated_at = ?, updated_by = ? WHERE id = ?", (now, who, auto_id))
    conn.execute("DELETE FROM tiktak_seen WHERE auto_id = ?", (auto_id,))
    store.write_audit(conn, now, who, "tiktak_delete", {"id": auto_id, "name": item["name"]})


def copy(conn, auto_id, now: str, who: str) -> int:
    item = get(conn, auto_id)
    new = conn.execute("INSERT INTO tiktak (name, trigger, conds, actions, hours_from, hours_to, per_order, per_day, created_at, created_by, "
                       "updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (("%s (копия)" % item["name"])[:MAX_NAME], json.dumps(item["trigger"], ensure_ascii=False), json.dumps(item["conds"], ensure_ascii=False),
                        json.dumps(item["actions"], ensure_ascii=False), item["hours_from"], item["hours_to"], item["per_order"], item["per_day"],
                        now, who, now, who)).lastrowid
    store.write_audit(conn, now, who, "tiktak_add", {"id": new, "name": item["name"], "copy_of": auto_id})
    return new


def _start(conn, item: dict, now: str) -> None:
    """From now on: enabled_at, the cursor at the newest message / record, the values of the watched field as they are now (no commit)."""
    kind = item["trigger"].get("kind")
    cursor = 0
    if kind == "client_msg":
        cursor = conn.execute("SELECT COALESCE(MAX(id), 0) FROM avito_message").fetchone()[0]
    elif kind in ("field", "payment"):
        cursor = conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_event").fetchone()[0]
        conn.execute("DELETE FROM tiktak_seen WHERE auto_id = ?", (item["id"],))
        ids = [r[0] for r in conn.execute("SELECT id FROM order_card")]
        values = _watch_values(conn, item, ids)
        conn.executemany("INSERT OR REPLACE INTO tiktak_seen (auto_id, order_id, value) VALUES (?,?,?)",
                         [(item["id"], oid, values.get(oid, "")) for oid in ids])
    conn.execute("UPDATE tiktak SET enabled_at = ?, cursor = ?, ran_at = ? WHERE id = ?", (now, cursor, now, item["id"]))


# ---- what is watched ------------------------------------------------------------------------------------------------------------------

def _std_value(conn, column: str, rows) -> Dict[int, str]:
    """{order: the value of a column of the card as a person reads it} (a point by its name, «да»/«нет»)."""
    out = {}
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")} if column == "point_id" else {}
    for oid, value in rows:
        if column == "point_id":
            out[oid] = names.get(value, "") if value else ""
        elif column == "prepay":
            out[oid] = "да" if value else "нет"
        elif column == "tags":
            out[oid] = ", ".join(orders.tag_list(value))
        else:
            out[oid] = str(value or "")
    return out


def _chunks(ids: List[int], size: int = 500):
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


def field_values(conn, key: str, ids: List[int]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    if key.startswith("std:"):
        column = key[4:]
        if column not in STD_FIELDS and column not in DATE_FIELDS:
            return out
        for part in _chunks(ids):
            out.update(_std_value(conn, column, conn.execute("SELECT id, %s FROM order_card WHERE id IN (%s)" % (column, ",".join("?" * len(part))), part)))
        return out
    from . import custom_fields
    try:
        field = custom_fields.get_field(conn, int(key[3:]))
    except Exception:                                              # noqa: BLE001 - a field gone: nothing is watched
        return out
    for part in _chunks(ids):
        for oid, value in conn.execute("SELECT entity_id, value FROM custom_value WHERE entity = 'order' AND field_id = ? AND entity_id IN (%s)"
                                       % ",".join("?" * len(part)), [field["id"]] + part):
            out[oid] = custom_fields.shown(field, value) if field["kind"] != "date" else value
    return out


def paid_values(conn, ids: List[int]) -> Dict[int, str]:
    """{order: the money got for it}: the prepayment of the card (ticked) and «Получено на карту» (rows not deleted)."""
    out: Dict[int, float] = {}
    for part in _chunks(ids):
        marks = ",".join("?" * len(part))
        for oid, prepay, amount in conn.execute("SELECT id, prepay, prepay_amount FROM order_card WHERE id IN (%s)" % marks, part):
            out[oid] = float(amount or 0) if prepay else 0.0
        for oid, amount in conn.execute("SELECT order_id, SUM(amount) FROM finance_card_receipt WHERE deleted_at = '' AND order_id IN (%s) "
                                        "GROUP BY order_id" % marks, part):
            out[oid] = out.get(oid, 0.0) + float(amount or 0)
    return {k: ("%.2f" % v) for k, v in out.items()}


def _watch_values(conn, item: dict, ids: List[int]) -> Dict[int, str]:
    trig = item["trigger"]
    return paid_values(conn, ids) if trig.get("kind") == "payment" else field_values(conn, trig.get("field", ""), ids)


# ---- the occasions --------------------------------------------------------------------------------------------------------------------

def _since(item: dict, now: str) -> str:
    start = _dt(item["enabled_at"]) or _dt(now)
    return _iso(max(start, _dt(now) - CATCH_UP))


def _open_stages(conn) -> List[int]:
    return [r[0] for r in conn.execute("SELECT id FROM order_stage WHERE kind = 'open'")]


def _in(ids: List[int]) -> str:
    return ",".join(str(int(i)) for i in ids) or "NULL"


def occasions(conn, item: dict, now: str) -> List[Tuple[int, str, str]]:
    """The (order, occasion key, what happened) of this automation not acted on yet: only of what happened since it is on. Writes only its
    cursor and the values it saw (the next look starts there)."""
    trig, since, out = item["trigger"], _since(item, now), []
    kind = trig.get("kind")
    now_dt = _dt(now)
    if kind == "enter":
        sql = "SELECT id, stage_id, entered_at FROM order_card WHERE entered_at >= ? AND entered_at <= ?"
        if trig.get("stages"):
            sql += " AND stage_id IN (%s)" % _in(trig["stages"])
        for oid, stage_id, entered in conn.execute(sql, (since, now)):
            out.append((oid, "enter:%s:%s" % (stage_id, entered), "вошёл в этап %s" % _shown(entered)))
    elif kind == "stale":
        hours = timedelta(hours=int(trig.get("hours") or 1))
        stages = trig.get("stages") or _open_stages(conn)
        for oid, stage_id, entered in conn.execute("SELECT id, stage_id, entered_at FROM order_card WHERE stage_id IN (%s) AND entered_at <= ? AND entered_at >= ?"
                                                   % _in(stages), (_iso(now_dt - hours), _iso(_dt(since) - hours))):
            out.append((oid, "stale:%s:%s" % (stage_id, entered), "на этапе %d ч (с %s)" % (trig["hours"], _shown(entered))))
    elif kind == "date":
        ids = [r[0] for r in conn.execute("SELECT id FROM order_card WHERE stage_id IN (%s)" % _in(_open_stages(conn)))]
        for oid, value in field_values(conn, trig["field"], ids).items():
            try:
                day = date.fromisoformat(str(value)[:10])
            except ValueError:
                continue
            moment = datetime.combine(day + timedelta(days=int(trig.get("days") or 0)), datetime.strptime(trig["time"], "%H:%M").time())
            if since <= _iso(moment) <= now:
                out.append((oid, "date:%s:%s" % (trig["field"], day.isoformat()), "дата %s" % day.strftime("%d.%m.%Y")))
    elif kind == "client_msg":
        last = {}
        top = item["cursor"]
        for mid, at, oid in conn.execute("SELECT m.id, m.at, c.order_id FROM avito_message m JOIN avito_chat c ON c.id = m.chat_row WHERE m.id > ? "
                                         "AND m.direction = 'in' AND m.kind NOT IN ('system', 'deleted') AND c.order_id IS NOT NULL ORDER BY m.id",
                                         (item["cursor"],)):
            top = max(top, mid)
            if str(at) >= since:
                last[oid] = (mid, at)                              # several messages in one look: one firing per order
        for oid, (mid, at) in last.items():
            out.append((oid, "msg:%d" % mid, "клиент написал %s" % _shown(at)))
        if top != item["cursor"]:
            conn.execute("UPDATE tiktak SET cursor = ? WHERE id = ?", (top, item["id"]))
    elif kind == "no_answer":
        hours = timedelta(hours=int(trig.get("hours") or 1))
        rows = conn.execute(
            "SELECT c.order_id, m.id, m.at FROM avito_chat c JOIN avito_message m ON m.chat_row = c.id WHERE c.order_id IS NOT NULL AND m.direction = 'out' "
            "AND m.kind NOT IN ('system', 'deleted') AND m.at <= ? AND m.at >= ? AND NOT EXISTS (SELECT 1 FROM avito_message x WHERE x.chat_row = c.id "
            "AND x.kind NOT IN ('system', 'deleted') AND (x.ts > m.ts OR (x.ts = m.ts AND x.id > m.id)))",
            (_iso(now_dt - hours), _iso(_dt(since) - hours))).fetchall()
        open_ids = set(_open_stages(conn))
        for oid, mid, at in rows:
            stage = conn.execute("SELECT stage_id FROM order_card WHERE id = ?", (oid,)).fetchone()
            if stage and stage[0] in open_ids:
                out.append((oid, "noans:%d" % mid, "клиент молчит %d ч после сообщения %s" % (trig["hours"], _shown(at))))
    elif kind in ("field", "payment"):
        top = conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_event").fetchone()[0]
        ids = {r[0] for r in conn.execute("SELECT DISTINCT order_id FROM order_event WHERE id > ? AND id <= ?", (item["cursor"], top))}
        ids |= {r[0] for r in conn.execute("SELECT id FROM order_card WHERE updated_at >= ?", (item["ran_at"] or since,))}
        if ids:
            ids_list = sorted(ids)
            now_values = _watch_values(conn, item, ids_list)
            seen = {}
            for part in _chunks(ids_list):
                seen.update({r[0]: r[1] for r in conn.execute("SELECT order_id, value FROM tiktak_seen WHERE auto_id = ? AND order_id IN (%s)"
                                                             % ",".join("?" * len(part)), [item["id"]] + part)})
            for oid in ids_list:
                new = now_values.get(oid, "0.00" if kind == "payment" else "")
                if kind == "field" and oid not in seen:            # an order new since it was on: its first value is where a change starts
                    conn.execute("INSERT OR REPLACE INTO tiktak_seen (auto_id, order_id, value) VALUES (?,?,?)", (item["id"], oid, new))
                    continue
                old = seen.get(oid, "0.00")
                if old == new:
                    continue
                conn.execute("INSERT OR REPLACE INTO tiktak_seen (auto_id, order_id, value) VALUES (?,?,?)", (item["id"], oid, new))
                if kind == "payment":
                    if float(new) > float(old):
                        out.append((oid, "paid:%s" % new, "оплата: было %s ₽, стало %s ₽" % (_money(old), _money(new))))
                elif not trig.get("value") or new.lower() == trig["value"].lower():
                    out.append((oid, "field:%s:%s" % (now, hashlib.sha1(new.encode("utf-8")).hexdigest()[:10]),
                                "«%s»: «%s» → «%s»" % (field_name(conn, trig["field"]), old[:60], new[:60])))
        conn.execute("UPDATE tiktak SET cursor = ? WHERE id = ?", (top, item["id"]))
    elif kind == "daily":
        moment = datetime.combine(now_dt.date(), datetime.strptime(trig["time"], "%H:%M").time())
        if moment.weekday() in (trig.get("weekdays") or range(7)) and since <= _iso(moment) <= now and now_dt - moment <= DAILY_LATE:
            stages = item["conds"].get("stages") or _open_stages(conn)
            for (oid,) in conn.execute("SELECT id FROM order_card WHERE stage_id IN (%s)" % _in(stages)):
                out.append((oid, "day:%s" % moment.date().isoformat(), "каждый день в %s" % trig["time"]))
    return out


def _money(value) -> str:
    return ("%.2f" % float(value or 0)).rstrip("0").rstrip(".")


def field_name(conn, key: str) -> str:
    if key.startswith("std:"):
        return STD_FIELDS.get(key[4:]) or DATE_FIELDS.get(key[4:]) or SET_FIELDS.get(key[4:], key)
    from . import custom_fields
    try:
        return custom_fields.get_field(conn, int(key[3:]))["name"]
    except Exception:                                              # noqa: BLE001
        return "поле удалено"


# ---- Если ------------------------------------------------------------------------------------------------------------------------------

def _chat_rows(conn, card_id) -> List[tuple]:
    from . import order_chain
    return conn.execute("SELECT id, account_id FROM avito_chat WHERE order_id = ?", (order_chain.chat_order(conn, card_id),)).fetchall()


def conditions(conn, item: dict, card: dict) -> List[Tuple[str, bool]]:
    """Each condition of «Если» in words and whether the order meets it."""
    c, out = item["conds"], []
    if c.get("pipelines"):
        out.append(("воронка", card["stage"].get("pipeline_id") in c["pipelines"]))
    if c.get("stages"):
        out.append(("этап", card["stage_id"] in c["stages"]))
    if c.get("channels"):
        from . import order_channel
        out.append(("канал", order_channel.of_orders(conn, [card["id"]]).get(card["id"], {}).get("id") in c["channels"]))
    if c.get("points"):
        out.append(("точка", card["point_id"] in c["points"]))
    chats = _chat_rows(conn, card["id"]) if any(k in c for k in ("accounts", "chat")) else []
    if c.get("accounts"):
        out.append(("аккаунт Авито", any(r[1] in c["accounts"] for r in chats)))
    if c.get("tag_has"):
        out.append(("тег «%s» есть" % c["tag_has"], c["tag_has"].lower() in [t.lower() for t in card["tags"]]))
    if c.get("tag_not"):
        out.append(("тега «%s» нет" % c["tag_not"], c["tag_not"].lower() not in [t.lower() for t in card["tags"]]))
    total = orders.totals(card["items"])["sale"] if card["items"] else 0.0
    if "sum_min" in c:
        out.append(("сумма от %s ₽" % c["sum_min"], total >= c["sum_min"]))
    if "sum_max" in c:
        out.append(("сумма до %s ₽" % c["sum_max"], total <= c["sum_max"]))
    if c.get("field"):
        f = c["field"]
        value = field_values(conn, f["key"], [card["id"]]).get(card["id"], "")
        name = field_name(conn, f["key"])
        if f["op"] == "empty":
            out.append(("поле «%s» пусто" % name, not value))
        elif f["op"] == "filled":
            out.append(("поле «%s» заполнено" % name, bool(value)))
        else:
            out.append(("поле «%s» = «%s»" % (name, f["value"]), value.lower() == f["value"].lower()))
    for key, yes, no, has in (("chat", "есть чат Авито", "нет чата Авито", bool(chats)), ("phone", "есть телефон", "нет телефона", bool(card["client_phone"])),
                              ("mim", "есть № MIM", "нет № MIM", bool(card["webmim_number"]))):
        if c.get(key) == "yes":
            out.append((yes, has))
        elif c.get(key) == "no":
            out.append((no, not has))
    return out


# ---- Сделать ---------------------------------------------------------------------------------------------------------------------------

def _owner(conn) -> str:
    from . import order_notify
    return order_notify.get_owner_login(conn)


def _office(conn) -> List[str]:
    from . import users
    return sorted(u["login"] for u in users.list_users(conn) if u["active"] and u["role"] in ("owner", "partner", "chats"))


def _responsible(conn, card: dict) -> str:
    from . import tasks
    owner = _owner(conn)
    return tasks.default_assignee(conn, owner, owner, card["id"])


def send_stop(conn, autosend_id) -> str:
    """For order_autosend before a message set by an automation goes: why it must not ('' when it may) — the automation switched off or
    deleted, its template switched off in «Шаблоны сообщений» or gone, the order closed since it was set (open then)."""
    row = conn.execute("SELECT s.auto_id, s.template_id, s.closed, t.enabled, t.deleted, a.order_id FROM tiktak_send s LEFT JOIN tiktak t ON t.id = s.auto_id "
                       "LEFT JOIN order_autosend a ON a.id = s.autosend_id WHERE s.autosend_id = ?", (int(autosend_id),)).fetchone()
    if row is None:
        return ""
    auto_id, template_id, closed, enabled, deleted, order_id = row
    if not enabled or deleted:
        return "автодействие выключено или удалено"
    from . import message_texts, order_templates as templates
    try:
        name = templates.get_template(conn, template_id)["name"]
    except OrderError:
        return "шаблон удалён"
    if not message_texts.enabled_name(conn, name):
        return message_texts.OFF_RESULT
    if not closed and order_id is not None:
        stage = conn.execute("SELECT s.kind FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (order_id,)).fetchone()
        if stage and stage[0] != "open":
            return "заказ закрыт после того, как сообщение поставлено"
    return ""


def window_due(item: dict, now: str) -> str:
    """When a message to the client may go: now inside the hours of the automation, else at the start of the next ones (ЧЧ:ММ local)."""
    moment = _dt(now)
    start, end = int(item["hours_from"]), int(item["hours_to"])
    if start <= moment.hour < end:
        return now[:16]
    day = moment.date() if moment.hour < start else moment.date() + timedelta(days=1)
    return "%sT%02d:00" % (day.isoformat(), start)


def describe_action(conn, action: dict) -> str:
    kind = action["kind"]
    try:
        if kind == "move":
            return "перевести на этап «%s»" % orders.get_stage(conn, action["stage"])["name"]
        if kind == "tag_add":
            return "поставить тег «%s»" % action["tag"]
        if kind == "tag_remove":
            return "снять тег «%s»" % action["tag"]
        if kind == "task":
            from . import tasks
            what = tasks.kind_choices(conn, with_hidden=True).get(action["task_kind"], "задача")
            return "задача «%s%s» %s, срок %s" % (what, (": " + action["title"]) if action["title"] else "",
                                                 TASK_TO.get(action["to"], action["to"]), "%d ч" % action["hours"] if action["hours"] else "сразу")
        if kind == "message":
            from . import order_templates as templates
            t = templates.get_template(conn, action["template"])
            return "сообщение %s «%s»" % ("клиенту в чат Авито" if t["audience"] == "client" else "менеджеру точки в ВК", t["name"])
        if kind == "notify":
            return "уведомление в %s %s" % ("Telegram" if action["channel"] == "telegram" else "колокольчик", NOTIFY_TO.get(action["to"], action["to"]))
        if kind == "staff_message":
            from . import order_templates as templates
            return "сообщение сотруднику %s «%s» (колокольчик и Telegram)" % (STAFF_TO.get(action["to"], action["to"]),
                                                                              templates.get_template(conn, action["template"])["name"])
        if kind == "supplier_mail":
            from . import supplier_mail
            return "письмо поставщику «%s»" % supplier_mail.names(conn)[action["mail"]]
        if kind == "set_field":
            value = action["value"]
            if action["field"] == "std:reserve_until":
                value = "сегодня + %s дн." % value
            return "заполнить «%s»: %s" % (field_name(conn, action["field"]), value)
    except Exception:                                              # noqa: BLE001 - a stage, a template gone: said so
        return "%s (настройка устарела: проверьте автодействие)" % ACTIONS.get(kind, kind)
    return ACTIONS.get(kind, kind)


def _message(conn, item: dict, action: dict, card: dict, now: str, who: str, dry: bool, log_id: int, vk: Optional[VkSend]) -> Tuple[str, str]:
    """A template to the client (queued as an auto message of the order: it goes in its hours, by order_autosend) or to the manager of the
    point in VK. Returns (status, line)."""
    from . import message_texts, order_points as points, order_templates as templates
    try:
        template = templates.get_template(conn, action["template"])
    except OrderError:
        return "error", "шаблон удалён из «Шаблонов сообщений»"
    if not message_texts.enabled_name(conn, template["name"]):
        return "skipped", "«%s»: %s" % (template["name"], message_texts.OFF_RESULT)
    text, missing = templates.render(conn, card, template["body"], now)
    if missing:
        return "error", "«%s» не отправлено: в заказе не хватает — %s" % (template["name"], ", ".join(missing))
    if template["audience"] == "client":
        from . import order_manager                                # the chat the messages of the order go to (the field «Чат Авито» too)
        chat, why = order_manager._client_chat(conn, card["id"])
        if chat is None:
            return "error", "«%s» не отправлено: %s" % (template["name"], why or "у заказа нет чата Авито")
        due = window_due(item, now)
        if dry:
            return "done", "сообщение клиенту «%s» %s: %s" % (template["name"], "сразу" if due == now[:16] else "в %s" % _shown(due), text[:300])
        from . import order_autosend
        send_id = order_autosend.add_system(conn, card["id"], due, text, now, who, commit=False)
        conn.execute("INSERT OR REPLACE INTO tiktak_send (autosend_id, auto_id, template_id, closed) VALUES (?,?,?,?)",
                     (send_id, item["id"], template["id"], 1 if card["stage"].get("kind") != "open" else 0))
        conn.commit()
        return "done", "сообщение клиенту «%s» %s" % (template["name"], "отправляется" if due == now[:16] else "уйдёт %s" % _shown(due))
    point = card.get("point")
    if not point:
        return "error", "«%s» не отправлено: у заказа нет точки" % template["name"]
    if points.in_panel(point):
        return "skipped", "«%s»: точка «%s» работает в панели, в ВК ей не пишем" % (template["name"], point["name"])
    peer = str(point.get("vk_peer_id") or "").strip()
    if not peer:
        return "error", "«%s» не отправлено: у точки «%s» не привязан ВК" % (template["name"], point["name"])
    from . import vk_send
    if len(text.strip()) > vk_send.VK_LIMIT:
        return "error", "«%s» не отправлено: длиннее %d знаков" % (template["name"], vk_send.VK_LIMIT)
    if dry:
        return "done", "сообщение точке «%s» в ВК: %s" % (point["name"], text[:300])
    if vk is None:
        return "error", "«%s» не отправлено: ВК не настроен (нет ключа сообщества)" % template["name"]
    vk(peer, text, random_id=int(hashlib.sha256(("tiktak-%d" % log_id).encode()).hexdigest()[:8], 16) % (2 ** 31 - 2) + 1)
    return "done", "сообщение точке «%s» в ВК отправлено" % point["name"]


def _do(conn, item: dict, action: dict, card: dict, now: str, who: str, dry: bool, log_id: int, vk, telegram, mail=None) -> Tuple[str, str]:
    """One action: (status done / skipped / error, the line of the journal). `dry`: nothing is done, the line says what would be."""
    from . import order_templates as templates
    kind = action["kind"]
    line = describe_action(conn, action)
    if kind == "move":
        try:
            target = orders.get_stage(conn, action["stage"])
        except OrderError:
            return "error", "этап удалён"
        if card["stage_id"] == target["id"]:
            return "skipped", "%s: заказ уже там" % line
        if dry:
            gaps = orders.missing_for(card, target, orders._placed_stage(conn, target))
            return ("error", "%s: не хватает — %s" % (line, ", ".join(gaps))) if gaps else ("done", line)
        if not orders.move_card(conn, card["id"], target["id"], now, who, None, chain=(card["stage_id"], target["id"])):
            return "skipped", "%s: заказ уже там" % line
        return "done", line
    if kind in ("tag_add", "tag_remove"):
        tags = [t for t in card["tags"] if t.lower() != action["tag"].lower()]
        if kind == "tag_add":
            if len(tags) != len(card["tags"]):
                return "skipped", "%s: тег уже есть" % line
            tags.append(action["tag"])
        elif len(tags) == len(card["tags"]):
            return "skipped", "%s: тега нет" % line
        if not dry:
            orders.update_card(conn, card["id"], {"tags": ",".join(tags)}, now, who)
        return "done", line
    if kind == "task":
        from . import tasks
        to = _responsible(conn, card) if action["to"] == "responsible" else _owner(conn) if action["to"] == "owner" else action["to"]
        title = templates.render(conn, card, action["title"], now)[0] if action["title"] else ""
        if not dry:
            due = (_dt(now) + timedelta(hours=action["hours"])).strftime("%Y-%m-%dT%H:%M")
            tasks.add(conn, kind=action["task_kind"], title=title, due_at=due, note="Поставлено автодействием «%s»" % item["name"], now=now,
                      author=who, assignee=to, owner_login=_owner(conn), order_id=card["id"])
        from . import users
        return "done", "%s (%s)" % (line, users.person_name(conn, to))
    if kind == "message":
        return _message(conn, item, action, card, now, who, dry, log_id, vk)
    if kind == "notify":
        logins = [_responsible(conn, card)] if action["to"] == "responsible" else _office(conn) if action["to"] == "office" else [action["to"]]
        text = "%s\nЗаказ №%d" % (templates.render(conn, card, action["text"], now)[0], card["id"])
        if dry:
            return "done", "%s: %s" % (line, text[:200])
        if action["channel"] == "telegram" and telegram is not None:
            return "done", "%s: %s" % (line, telegram(logins, text))
        from . import critical
        ok = critical.note(conn, logins, text, now)
        suffix = "" if action["channel"] == "bell" else " (Telegram недоступен — в колокольчик)"
        return ("done", line + suffix) if ok else ("error", "%s: колокольчик не записан" % line)
    if kind == "staff_message":
        try:
            template = templates.get_template(conn, action["template"])
        except OrderError:
            return "error", "%s: шаблон удалён" % line
        to = _responsible(conn, card) if action["to"] == "responsible" else action["to"]
        body, missing = templates.render(conn, card, template["body"], now)
        if missing:
            return "error", "%s: в заказе не хватает — %s" % (line, ", ".join(missing))
        text = "%s\nЗаказ №%d" % (body, card["id"])
        from . import users
        if dry:
            return "done", "%s (%s): %s" % (line, users.person_name(conn, to), text[:200])
        from . import critical
        parts = ["колокольчик" if critical.note(conn, [to], text, now) else "колокольчик не записан"]
        if telegram is not None:
            parts.append(telegram([to], text))
        return ("done" if parts[0] == "колокольчик" else "error"), "%s (%s): %s" % (line, users.person_name(conn, to), "; ".join(parts))
    if kind == "supplier_mail":
        from . import supplier_mail
        if dry:
            if not supplier_mail.is_order_template(conn, action["mail"]):
                return "error", "%s: шаблона письма больше нет (удалён)" % line
            if not supplier_mail.enabled(conn, action["mail"]):
                return "skipped", "%s: шаблон письма выключен" % line
            got = supplier_mail.draft(conn, action["mail"], card, now)
            return ("error", "%s: у заказа нет — %s" % (line, ", ".join(got["missing"]))) if got["missing"] else ("done", "%s: %s" % (line, got["subject"]))
        if mail is None:
            return "error", "%s: почта не настроена (Подключения → Почта)" % line
        due = mail_due(conn, now)
        if due != now[:16]:                                        # out of the hours of the letters: it waits (the owner 2026-12-10)
            conn.execute("INSERT INTO tiktak_mail (log_id, auto_id, order_id, mail_key, due_at, status, created_at, closed) VALUES (?,?,?,?,?, 'pending', ?, ?)",
                         (log_id, item["id"], card["id"], action["mail"], due, now, 1 if card["stage"].get("kind") != "open" else 0))
            conn.commit()
            return "done", "%s уйдёт %s (рабочее время писем)" % (line, _shown(due))
        try:
            mail(action["mail"], card)
        except supplier_mail.MailError as err:
            return "error", "%s: %s" % (line, str(err)[:200])
        return "done", line + " отправлено"
    if kind == "set_field":
        key, value = action["field"], action["value"]
        if dry:
            return "done", line
        if key == "std:responsible":
            orders.update_card(conn, card["id"], {"responsible": value}, now, who)
        elif key == "std:comment":
            comment = ((card["comment"] or "") + "\n" + templates.render(conn, card, value, now)[0]).strip()[:orders.MAX_COMMENT]
            orders.update_card(conn, card["id"], {"comment": comment}, now, who)
        elif key == "std:reserve_until":
            orders.update_card(conn, card["id"], {"reserve_until": (_dt(now).date() + timedelta(days=int(value))).isoformat()}, now, who)
        else:
            from . import custom_fields
            custom_fields.save_values(conn, "order", card["id"], {int(key[3:]): value}, now, who)
        return "done", line
    return "error", "неизвестное действие"


def _act(conn, item: dict, card: dict, now: str, who: str, dry: bool, log_id: int = 0, vk=None, telegram=None, mail=None) -> List[Tuple[str, str]]:
    """Every action in order; one that fails is written and the next goes on (the owner: an unsent message stops nothing)."""
    out = []
    for action in item["actions"]:
        try:
            card = orders.get_card(conn, card["id"])                 # as it is now: the action before may have changed it
            out.append(_do(conn, item, action, card, now, who, dry, log_id, vk, telegram, mail))
        except Exception as err:                                   # noqa: BLE001 - one action never stops the others
            if not dry:
                conn.rollback()
            if not isinstance(err, (OrderError, ValueError)):
                log.exception("tiktak %s action %s on order %s", item["id"], action.get("kind"), card["id"])
            out.append(("error", "%s: %s" % (describe_action(conn, action), str(err)[:200] or type(err).__name__)))
    return out


def _outcome(results: List[Tuple[str, str]]) -> str:
    states = {s for s, _ in results}
    if states <= {"skipped"}:
        return "skipped"
    if "error" not in states:
        return "done"
    return "error" if states <= {"error", "skipped"} else "partial"


def _limit(conn, item: dict, order_id: int, now: str) -> str:
    """Why this firing must not go for a limit ('' when it may)."""
    fired = "status IN ('done', 'partial', 'error', 'running')"
    if item["per_order"] and conn.execute("SELECT COUNT(*) FROM tiktak_log WHERE auto_id = ? AND order_id = ? AND %s" % fired,
                                          (item["id"], order_id)).fetchone()[0] >= item["per_order"]:
        return "лимит: не больше %d раз на один заказ" % item["per_order"]
    if conn.execute("SELECT COUNT(*) FROM tiktak_log WHERE auto_id = ? AND at >= ? AND %s" % fired, (item["id"], now[:10])).fetchone()[0] >= item["per_day"]:
        return "лимит: не больше %d раз в день" % item["per_day"]
    if conn.execute("SELECT COUNT(*) FROM tiktak_log WHERE order_id = ? AND at >= ? AND %s" % fired, (order_id, now[:10])).fetchone()[0] >= LOOP_DAY:
        return "защита от петли: на заказе уже %d срабатываний автодействий за день" % LOOP_DAY
    hour_ago = _iso(_dt(now) - timedelta(hours=1))
    if conn.execute("SELECT COUNT(*) FROM tiktak_log WHERE order_id = ? AND at >= ? AND %s" % fired, (order_id, hour_ago)).fetchone()[0] >= LOOP_HOUR:
        return "защита от петли: на заказе уже %d срабатываний автодействий за час" % LOOP_HOUR
    return ""


def _fire(conn, item: dict, order_id: int, okey: str, what: str, now: str, vk, telegram, mail=None) -> str:
    """One occasion of one order: checked, claimed once (UNIQUE), done, written. Returns the status, '' when it was taken already."""
    if conn.execute("SELECT 1 FROM tiktak_log WHERE auto_id = ? AND order_id = ? AND okey = ?", (item["id"], order_id, okey)).fetchone():
        return ""
    try:
        card = orders.get_card(conn, order_id)
    except OrderError:
        return ""
    failed = [name for name, ok in conditions(conn, item, card) if not ok]
    why = ("не выполнено условие: %s" % ", ".join(failed)) if failed else _limit(conn, item, order_id, now)
    if why:
        if item["trigger"].get("kind") == "daily":                 # the orders of a schedule that do not fit are many: not written
            return "skipped"
        conn.execute("INSERT OR IGNORE INTO tiktak_log (auto_id, order_id, okey, at, status, result) VALUES (?,?,?,?, 'skipped', ?)",
                     (item["id"], order_id, okey, now, "%s — %s" % (what, why)))
        conn.commit()
        return "skipped"
    cur = conn.execute("INSERT OR IGNORE INTO tiktak_log (auto_id, order_id, okey, at, status, result) VALUES (?,?,?,?, 'running', ?)",
                       (item["id"], order_id, okey, now, what))
    conn.commit()
    if cur.rowcount != 1:
        return ""
    log_id = cur.lastrowid
    who = AUTHOR % item["name"]
    try:
        results = _act(conn, item, card, now, who, False, log_id, vk, telegram, mail)
    except Exception as err:                                       # noqa: BLE001 - never a row left «running» (it counts in the limits)
        conn.rollback()
        log.exception("tiktak %s on order %s", item["id"], order_id)
        results = [("error", "сбой: %s" % type(err).__name__)]
    status = _outcome(results)
    text = "%s — %s" % (what, "; ".join("%s%s" % ("" if s == "done" else "[%s] " % STATUS_NAMES[s], line) for s, line in results))
    conn.execute("UPDATE tiktak_log SET status = ?, result = ? WHERE id = ?", (status, text[:4000], log_id))
    try:
        orders.add_event(conn, order_id, now, who, EVENT, "Автодействие «%s»: %s" % (item["name"], text[:1500]), level="grey")
    except Exception:                                              # noqa: BLE001 - the firing is written in the journal of «Тик-Так» anyway
        conn.rollback()
        conn.execute("UPDATE tiktak_log SET status = ?, result = ? WHERE id = ?", (status, text[:4000], log_id))
    conn.commit()
    return status


def mail_hours(conn) -> Tuple[int, int]:
    raw = str(store.get_state(conn, MAIL_HOURS_KEY) or "")
    try:
        start, end = (int(x) for x in raw.split("-"))
        if 0 <= start < end <= 24:
            return start, end
    except ValueError:
        pass
    return MAIL_HOURS


def set_mail_hours(conn, start, end, now: str, who: str) -> None:
    start, end = _int(start, 0, 23, "Письма поставщику с"), _int(end, 1, 24, "Письма поставщику до")
    if start >= end:
        raise TikTakError("Часы писем поставщику: «с» раньше, чем «до».")
    was = "%d-%d" % mail_hours(conn)
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (MAIL_HOURS_KEY, "%d-%d" % (start, end)))
    store.write_audit(conn, now, who, "tiktak_mail_hours", {"was": was, "now": "%d-%d" % (start, end)})


def mail_due(conn, now: str) -> str:
    """When a letter to the supplier may go: now inside its hours, else at the start of the next ones (ЧЧ:ММ local)."""
    start, end = mail_hours(conn)
    return window_due({"hours_from": start, "hours_to": end}, now)


def run_mail(conn, now: str, mail: Optional[Mail]) -> int:
    """The letters that waited for the hours: each once (claimed), only while its automation is on; the outcome in the journal of the firing."""
    sent = 0
    if mail is None:
        return 0
    stuck = _iso(_dt(now) - timedelta(minutes=10))                # a run cut off while sending: never sent again, shown as an error
    for row_id, log_id in conn.execute("SELECT id, log_id FROM tiktak_mail WHERE status = 'sending' AND done_at < ?", (stuck,)).fetchall():
        _mail_done(conn, row_id, log_id, "error", "неизвестно, ушло ли (отправка прервалась): проверьте почту", now)
    for row_id, log_id, auto_id, order_id, key, due, closed in conn.execute(
            "SELECT id, log_id, auto_id, order_id, mail_key, due_at, closed FROM tiktak_mail WHERE status = 'pending' AND due_at <= ? ORDER BY id",
            (now[:16],)).fetchall():
        if conn.execute("UPDATE tiktak_mail SET status = 'sending', done_at = ? WHERE id = ? AND status = 'pending'", (now, row_id)).rowcount != 1:
            conn.rollback()
            continue
        conn.commit()
        from . import supplier_mail
        try:
            why = _mail_stop(conn, auto_id, order_id, due, closed, now)
            if why:
                status, result = ("error" if why.startswith("не ушло") else "cancelled"), "не отправлено: %s" % why
            else:
                mail(key, orders.get_card(conn, order_id))
                status, result = "sent", "отправлено"
        except (supplier_mail.MailError, OrderError) as err:
            status, result = "error", "не отправлено: %s" % str(err)[:200]
        except Exception as err:                                   # noqa: BLE001 - one letter never stops the others
            conn.rollback()
            log.exception("tiktak letter %s", row_id)
            status, result = "error", "не отправлено: сбой %s" % type(err).__name__
        _mail_done(conn, row_id, log_id, status, result, now)
        sent += 1 if status == "sent" else 0
    return sent


def _mail_done(conn, row_id, log_id, status: str, result: str, now: str) -> None:
    conn.execute("UPDATE tiktak_mail SET status = ?, result = ?, done_at = ? WHERE id = ?", (status, result, now, row_id))
    conn.execute("UPDATE tiktak_log SET result = result || ? WHERE id = ?", (" · письмо поставщику %s %s" % (_shown(now), result), log_id))
    conn.commit()


def _mail_stop(conn, auto_id, order_id, due: str, closed, now: str) -> str:
    """Why a letter that waited must not go now ('' when it may): too late, the automation off, the order gone, closed since it was set,
    its «Если» no longer met."""
    if _dt(now) - _dt(due) > CATCH_UP:
        return "не ушло вовремя (система не отправляла письма с %s)" % _shown(due)
    try:
        item = get(conn, auto_id)
    except TikTakError:
        return "автодействие удалено"
    if not item["enabled"]:
        return "автодействие выключено"
    try:
        card = orders.get_card(conn, order_id)
    except OrderError:
        return "заказ удалён"
    if not closed and card["stage"].get("kind") != "open":
        return "заказ закрыт («%s»)" % card["stage"]["name"]
    failed = [name for name, ok in conditions(conn, item, card) if not ok]
    return ("больше не выполнено условие: %s" % ", ".join(failed)) if failed else ""


def run(conn, now: str, vk: Optional[VkSend] = None, telegram: Optional[Telegram] = None, mail: Optional[Mail] = None) -> Dict[str, int]:
    """Every minute: each automation switched on, its occasions since it was on, each once. One automation, one order never stops the others.
    First the letters to the supplier that waited for their hours."""
    made = {"done": 0, "partial": 0, "error": 0, "skipped": 0}
    try:
        run_mail(conn, now, mail)
    except Exception:                                              # noqa: BLE001
        conn.rollback()
        log.exception("tiktak letters")
    budget = MAX_PER_RUN
    for item in listing(conn, with_off=False):
        try:
            found = occasions(conn, item, now)
            conn.execute("UPDATE tiktak SET ran_at = ? WHERE id = ?", (now, item["id"]))
            conn.commit()
        except Exception:                                          # noqa: BLE001
            conn.rollback()
            log.exception("tiktak %s: occasions", item["id"])
            continue
        for order_id, okey, what in found:
            if budget <= 0 and item["trigger"].get("kind") not in EVENT_TRIGGERS:
                break                                              # recounted next minute (each occasion stays once: UNIQUE)
            try:
                status = _fire(conn, item, order_id, okey, what, now, vk, telegram, mail)
            except Exception:                                      # noqa: BLE001
                conn.rollback()
                log.exception("tiktak %s on order %s", item["id"], order_id)
                continue
            if status:
                made[status] = made.get(status, 0) + 1
                budget -= 1 if status != "skipped" else 0
    return made


# ---- «Проверить на заказе», the journal, the words --------------------------------------------------------------------------------------

def trigger_text(conn, trig: dict) -> str:
    kind = trig.get("kind")
    stages = ", ".join("«%s»" % s["name"] for s in orders.all_stages(conn) if s["id"] in (trig.get("stages") or []))
    if kind == "enter":
        return "заказ вошёл в этап %s" % (stages or "(любой)")
    if kind == "stale":
        return "заказ %d ч на этапе %s" % (trig["hours"], stages or "(любом открытом)")
    if kind == "field":
        return "изменилось поле «%s»%s" % (field_name(conn, trig["field"]), (" на «%s»" % trig["value"]) if trig.get("value") else "")
    if kind == "date":
        days = int(trig.get("days") or 0)
        shift = "в день" if not days else ("за %d дн. до" % -days if days < 0 else "через %d дн. после" % days)
        return "%s даты «%s», в %s" % (shift, field_name(conn, trig["field"]), trig["time"])
    if kind == "client_msg":
        return "клиент написал в чат Авито заказа"
    if kind == "no_answer":
        return "клиент не отвечает %d ч на наше сообщение в чате" % trig["hours"]
    if kind == "payment":
        return "оплата по заказу (предоплата или «Получено на карту»)"
    if kind == "daily":
        names = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
        days = trig.get("weekdays") or list(range(7))
        return "каждый день в %s%s по открытым заказам" % (trig["time"], "" if len(days) == 7 else " (%s)" % ", ".join(names[d] for d in days))
    return TRIGGERS.get(kind, "?")


def conds_text(conn, item: dict) -> List[str]:
    c, out = item["conds"], []
    pairs = (("pipelines", "SELECT id, name FROM order_pipeline", "воронка"), ("stages", "SELECT id, name FROM order_stage", "этап"),
             ("channels", "SELECT id, label FROM split_channel", "канал"), ("points", "SELECT id, name FROM point", "точка"),
             ("accounts", "SELECT id, name FROM account", "аккаунт"))
    for key, sql, word in pairs:
        if c.get(key):
            names = {r[0]: r[1] for r in conn.execute(sql)}
            out.append("%s: %s" % (word, ", ".join("«%s»" % names.get(i, "удалено") for i in c[key])))
    if c.get("tag_has"):
        out.append("тег «%s» есть" % c["tag_has"])
    if c.get("tag_not"):
        out.append("тега «%s» нет" % c["tag_not"])
    if "sum_min" in c:
        out.append("сумма от %s ₽" % c["sum_min"])
    if "sum_max" in c:
        out.append("сумма до %s ₽" % c["sum_max"])
    if c.get("field"):
        f = c["field"]
        out.append("поле «%s» %s" % (field_name(conn, f["key"]), {"empty": "пусто", "filled": "заполнено"}.get(f["op"], "= «%s»" % f["value"])))
    for key, yes, no in (("chat", "есть чат Авито", "нет чата Авито"), ("phone", "есть телефон", "нет телефона"), ("mim", "есть № MIM", "нет № MIM")):
        if c.get(key):
            out.append(yes if c[key] == "yes" else no)
    return out


def check_on_order(conn, auto_id, order_id, now: str) -> dict:
    """«Проверить на заказе №…»: the conditions on this order and what each action would do now. Nothing is done, sent nor written."""
    item = get(conn, auto_id)
    try:
        card = orders.get_card(conn, int(order_id))
    except (OrderError, TypeError, ValueError):
        raise TikTakError("Заказа №%s нет." % order_id)
    conds = conditions(conn, item, card)
    actions = _act(conn, item, card, now, AUTHOR % item["name"], True)
    conn.rollback()                                                # nothing of a check is kept
    return {"order": card["id"], "when": trigger_text(conn, item["trigger"]), "conds": conds, "fits": all(ok for _, ok in conds),
            "actions": [{"status": s, "text": t} for s, t in actions], "limit": _limit(conn, item, card["id"], now)}


def journal(conn, auto_id=None, status: str = "", order_id=None, limit: int = 200) -> List[dict]:
    sql, args = ("SELECT l.id, l.auto_id, t.name, l.order_id, l.at, l.status, l.result FROM tiktak_log l LEFT JOIN tiktak t ON t.id = l.auto_id "
                 "WHERE l.status != 'running'"), []
    if auto_id:
        sql += " AND l.auto_id = ?"
        args.append(int(auto_id))
    if status in STATUS_NAMES:
        sql += " AND l.status = ?"
        args.append(status)
    if order_id:
        sql += " AND l.order_id = ?"
        args.append(int(order_id))
    rows = conn.execute(sql + " ORDER BY l.id DESC LIMIT ?", args + [limit]).fetchall()
    return [{"id": r[0], "auto_id": r[1], "name": r[2] or "удалено", "order_id": r[3], "at": r[4], "status": r[5],
             "status_name": STATUS_NAMES.get(r[5], r[5]), "result": r[6]} for r in rows]


def stats(conn, now: str) -> Dict[int, dict]:
    """{automation: {"week": firings in 7 days, "last": the last moment}} for the list."""
    week = _iso(_dt(now) - timedelta(days=7))
    out = {}
    for auto_id, count, last in conn.execute("SELECT auto_id, SUM(CASE WHEN at >= ? AND status IN ('done', 'partial', 'error') THEN 1 ELSE 0 END), "
                                             "MAX(CASE WHEN status IN ('done', 'partial', 'error') THEN at END) FROM tiktak_log GROUP BY auto_id", (week,)):
        out[auto_id] = {"week": int(count or 0), "last": last or ""}
    return out


# ---- the list of «Тик-Так»: who an automation acts for, the built-in ones, the switch of several (the owner 2026-12-25) ---------------------

TO_KINDS = {"client": "Клиенту", "point": "Точке", "manager": "Менеджеру", "supplier": "Поставщику", "system": "Системе (тег, этап, поле)"}
_TEXT_TO = {"client": "client", "point": "point", "manager": "manager"}
BULK_MAX = 300


def recipients(conn, item: dict) -> List[str]:
    """The keys of TO_KINDS an own automation acts for, in the order of its actions (the filter «Кому» of the list)."""
    from . import order_templates as templates
    out: List[str] = []
    for action in item.get("actions") or []:
        kind = action.get("kind")
        if kind == "message":
            try:
                who = "client" if templates.get_template(conn, int(action.get("template") or 0))["audience"] == "client" else "point"
            except (OrderError, ValueError, TypeError):
                who = "client"
        elif kind in ("task", "notify", "staff_message"):
            who = "manager"
        elif kind == "supplier_mail":
            who = "supplier"
        else:
            who = "system"
        if who not in out:
            out.append(who)
    return out


def builtins(conn) -> List[dict]:
    """The texts the panel sends by itself («Шаблоны сообщений», message_texts.TEXTS) as the built-in automations of the list: when they go
    and to whom; their switch is the one of «Шаблоны сообщений» (message_texts.enabled / switch). Their logic is not changed here."""
    from . import message_texts
    return [{"key": t["key"], "name": t["name"], "when": t["when"], "to": [_TEXT_TO.get(t["to"], "manager")], "enabled": message_texts.enabled(conn, t["key"]),
             "do": "сообщение " + {"client": "клиенту", "point": "точке в ВК", "manager": "менеджеру"}.get(t["to"], "менеджеру")}
            for t in message_texts.TEXTS]


def bulk_plan(conn, auto_ids, text_keys, on: bool) -> List[dict]:
    """«Было → станет» of switching several at once: one row per chosen automation (own: `id`; built-in: `key`) with its state now and
    after; an unknown or deleted one is left out. Nothing is changed."""
    from . import message_texts
    rows: List[dict] = []
    seen_ids, seen_keys = set(), set()
    for raw in list(auto_ids or [])[:BULK_MAX]:
        if not str(raw).isdigit() or int(raw) in seen_ids:
            continue
        seen_ids.add(int(raw))
        try:
            item = get(conn, int(raw))
        except TikTakError:
            continue
        rows.append({"kind": "own", "id": item["id"], "name": item["name"], "was": item["enabled"], "will": bool(on)})
    for key in list(text_keys or [])[:BULK_MAX]:
        if key in seen_keys or key not in message_texts.BY_KEY:
            continue
        seen_keys.add(key)
        rows.append({"kind": "builtin", "key": key, "name": message_texts.BY_KEY[key]["name"], "was": message_texts.enabled(conn, key),
                     "will": bool(on)})
    return rows


def bulk_apply(conn, rows: List[dict], now: str, who: str) -> List[dict]:
    """Switches the rows of bulk_plan whose state changes (each with its own journal line, as one by one); returns the changed rows."""
    from . import message_texts
    changed = []
    for row in rows:
        if row["was"] == row["will"]:
            continue
        done = set_enabled(conn, row["id"], row["will"], now, who) if row["kind"] == "own" else message_texts.switch(conn, row["key"], row["will"], who, now)
        if done:
            changed.append(row)
    conn.commit()
    return changed


# ---- the ready examples (off) ----------------------------------------------------------------------------------------------------------

RESERVE_TEMPLATE = ("Клиенту: резерв истекает завтра", "client",
                    "Здравствуйте! Напоминаем: заказ {order_label} ждёт вас на точке «{point}», резерв до {hold_until}. "
                    "Если планы изменились, напишите нам, пожалуйста.")


def ensure_presets(conn, now: str, who: str = "система") -> int:
    """The two examples of the owner, once, switched off: «3 дня нет ответа клиента — задача позвонить», «Резерв истекает завтра — сообщение
    клиенту» (its template is added to «Шаблоны сообщений» when there is none of that name). Returns how many were made."""
    if store.get_state(conn, PRESETS_KEY):
        return 0
    from . import order_templates as templates
    made = 0
    try:
        save(conn, None, name="3 дня нет ответа клиента — задача позвонить", trigger={"kind": "no_answer", "hours": 72},
             conds={"chat": "yes"}, actions=[{"kind": "task", "task_kind": "callback", "title": "Клиент 3 дня не отвечает в чате", "to": "responsible",
                                              "hours": 0}], now=now, who=who, preset="no_answer")
        made += 1
        found = next((t for t in templates.list_templates(conn) if t["name"] == RESERVE_TEMPLATE[0]), None)
        template_id = found["id"] if found else templates.add_template(conn, *RESERVE_TEMPLATE)
        save(conn, None, name="Резерв истекает завтра — сообщение клиенту", trigger={"kind": "date", "field": "std:reserve_until", "days": -1, "time": "12:00"},
             conds={"chat": "yes"}, actions=[{"kind": "message", "template": template_id}], now=now, who=who, preset="reserve_tomorrow")
        made += 1
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (PRESETS_KEY, now))
        conn.commit()
    except Exception:                                              # noqa: BLE001 - the page opens without them, the next opening tries again
        conn.rollback()
        log.exception("tiktak presets")
        return 0
    return made
