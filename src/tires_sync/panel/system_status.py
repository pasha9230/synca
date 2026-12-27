"""«Настройки → История → Состояние системы» (the owner 2026-12-24: «в панели видеть, что происходит: заходя, понимать, что произошло и что
не работает на конкретный момент»; the watchdog's Telegram says only «панель сообщила о сбое»).

Nothing new is measured here and nothing goes outside: the lights are the checks of /health (routes_health.checks), the exchanges are what
the panel already writes (the breakers of the outside services — reliability.status, the readiness of the suppliers — service.readiness,
the Google table — order_sheet.status, the site's queue — site_outbox), the journal is the journal of actions (the alerts and notices the
commands write, the pauses of a service) plus the turns of the /health checks: a check that turns red or green is written once
(`health_fail` / `health_ok`), by the watchdog's /health or by this page, whoever sees the turn first. The state of the checks is in
app_state STATE_KEY: {key of a check: the UTC moment it turned red}."""
from __future__ import annotations

import calendar
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from .. import store

log = logging.getLogger(__name__)

STATE_KEY = "health_state"
JOURNAL_DAYS = 7
JOURNAL_LIMIT = 200
JOURNAL_ACTIONS = ("alert", "notice", "service_pause", "health_fail", "health_ok")
FAIL_ACTIONS = ("alert", "service_pause", "health_fail")
MOSCOW = timedelta(hours=3)


def _key(line: dict) -> str:
    return "%s:%s" % (line["code"], line["account"]) if line.get("account") else line["code"]


def _load(raw: Optional[str]) -> Dict[str, str]:
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def record(conn, lines: List[dict], utc_now: datetime) -> None:
    """Write the turns of the checks into the journal: a check red now and green before → `health_fail`, green now and red before →
    `health_ok`. One writer per turn: the state changes only where it still holds what was read (two /health at once write it once).
    A busy base is never worth the answer: the turn is then written by the next look."""
    stamp = utc_now.isoformat(timespec="seconds")
    try:
        busy = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        conn.execute("PRAGMA busy_timeout = 1000")                  # the watchdog's /health never waits long for the cycle's lock
    except sqlite3.Error:
        busy = None
    try:
        _record(conn, lines, stamp)
    finally:
        if busy is not None:
            try:
                conn.execute("PRAGMA busy_timeout = %d" % int(busy))
            except sqlite3.Error:
                pass


def _record(conn, lines: List[dict], stamp: str) -> None:
    try:
        raw = store.get_state(conn, STATE_KEY)
        before = _load(raw)
        after = {}
        for line in lines:
            if not line["ok"]:
                after[_key(line)] = before.get(_key(line), stamp)
        if after == before:
            return
        value = json.dumps(after, ensure_ascii=False, sort_keys=True)
        if raw is None:
            changed = conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (STATE_KEY, value)).rowcount
        else:
            changed = conn.execute("UPDATE app_state SET value = ? WHERE key = ? AND value = ?", (value, STATE_KEY, raw)).rowcount
        if changed != 1:
            conn.rollback()
            return
        labels = {_key(line): line for line in lines}
        for key in sorted(set(after) - set(before)):
            line = labels[key]
            _audit(conn, stamp, "health_fail", {"check": key, "text": "%s — сбой. %s" % (line["label"], line["reason"])})
        for key in sorted(set(before) - set(after)):
            line = labels.get(key)
            text = ("%s — снова работает" % line["label"]) if line else "Проверка «%s» больше не проводится" % key
            _audit(conn, stamp, "health_ok", {"check": key, "text": text, "since": before[key]})
        conn.commit()
    except sqlite3.Error:
        log.warning("the turns of the health checks were not written", exc_info=True)
        try:
            conn.rollback()
        except sqlite3.Error:
            pass


def _epoch(utc_now: datetime) -> float:
    return float(calendar.timegm(utc_now.timetuple()))


def _audit(conn, stamp: str, action: str, detail: dict) -> None:
    """A row of the journal in the same transaction as the state (store.write_audit commits each row)."""
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (stamp, "system", action, json.dumps(detail, ensure_ascii=False)))


def _fmt(value: Optional[datetime]) -> str:
    return value.strftime("%d.%m %H:%M") if value else ""


def lights(conn, utc_now: datetime) -> List[dict]:
    """The lines «сейчас» (routes_health.checks) with the times as text, Moscow."""
    from .routes_health import checks
    return [dict(line, last_text=_fmt(line["last"]), since_text=_fmt(line["since"])) for line in checks(conn, utc_now)]


def alarm_count(conn, utc_now: datetime) -> int:
    """The number of red things for «Главная → Что сделать»: the red checks of /health and the outside services in a pause. Cheap (a few
    queries), no files of the supplier are read."""
    from .. import reliability
    from .routes_health import checks
    red = sum(1 for line in checks(conn, utc_now) if not line["ok"])
    return red + sum(1 for s in reliability.status(conn, now=_epoch(utc_now)) if s["state"] == "pause")


def _utc_text(value: str) -> str:
    try:
        return (datetime.fromisoformat(str(value)[:19]) + MOSCOW).strftime("%d.%m %H:%M")
    except ValueError:
        return ""


LOOPBACK = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def proxy_row(trust: int, address: str, headers) -> dict:
    """Does the panel see the visitors' own addresses: the request came through a proxy of this machine (its headers are there, the address
    is the machine's own) while PANEL_TRUST_PROXY is off — then the limit of wrong passwords counts everybody as one. Only told here."""
    title = "Адреса посетителей"
    if not trust and address in LOOPBACK and any(headers.get(h) for h in ("X-Forwarded-For", "X-Real-IP", "X-Forwarded-Proto")):
        return {"level": "warn", "title": title, "href": "",
                "detail": "панель работает за прокси, но доверие к нему не включено: все посетители видны с одного адреса, и пять чужих неверных "
                          "паролей закроют вход всем. Нужна строка PANEL_TRUST_PROXY=1 в настройках сервера и перезапуск панели"}
    return {"level": "ok", "title": title, "detail": "замечаний нет", "href": ""}


def exchanges(app, conn, utc_now: datetime) -> List[dict]:
    """The background exchanges the panel already records: [{title, rows: [{level ok|warn|bad|none, title, detail, href}]}]. A part that
    fails to read is shown as «не удалось прочитать», never breaks the page; nothing known — «нет данных»."""
    groups = []

    def part(title, build):
        try:
            rows = build()
        except Exception:                                             # noqa: BLE001 - one broken part never breaks the page
            log.exception("a part of «Состояние системы» failed: %s", title)
            rows = [{"level": "warn", "title": title, "detail": "не удалось прочитать состояние — сообщите разработчику", "href": ""}]
        groups.append({"title": title, "rows": rows or [{"level": "none", "title": title, "detail": "нет данных", "href": ""}]})

    def services():
        from .. import reliability
        rows = []
        for s in reliability.status(conn, now=_epoch(utc_now)):
            if s["state"] == "pause":
                level, detail = "bad", "пауза до %s после %d сбоев подряд" % (s["until"], s["fails"])
            elif s["state"] == "trial":
                level, detail = "warn", "пауза закончилась, следующий запрос пробный"
            else:
                level, detail = "ok", "работает" + (", сбоев подряд: %d" % s["fails"] if s["fails"] else "")
            if s["last_error_at"]:
                detail += "; последний сбой %s%s" % (s["last_error_at"], " (%s)" % s["last_error"] if s["last_error"] else "")
            rows.append({"level": level, "title": s["label"], "detail": detail, "href": "/connections"})
        return rows

    def suppliers():
        from . import service
        from .routes_main import context
        conn_, settings, parsed, ref = context(app)
        steps = service.readiness(conn_, app.config["UNLOAD_PATH"], parsed, ref, settings, utc_now)
        return [{"level": s["level"], "title": s["title"], "detail": s["detail"], "href": s["href"]} for s in steps]

    def chats():
        from .. import connections
        rows = []
        for account in connections.list_chat_accounts(conn):
            last = conn.execute("SELECT MAX(synced_at) FROM avito_chat WHERE synced_at != '' AND account_id = ?", (account["id"],)).fetchone()[0]
            when = str(last or "")[:16].replace("T", " ")
            try:
                shown = datetime.fromisoformat(when).strftime("%d.%m %H:%M") if when else ""
            except ValueError:
                shown = ""
            rows.append({"level": "ok" if shown else "none", "title": "Чаты «%s»" % connections.display_name(conn, account["id"]),
                         "detail": ("последнее чтение %s" % shown) if shown else "нет данных о чтении", "href": "/chats"})
        return rows

    def sheet():
        from .. import order_sheet
        if not order_sheet.enabled(conn):
            return [{"level": "none", "title": "Google-таблица заказов", "detail": "не подключена", "href": "/connections/sheet"}]
        st = order_sheet.status(conn)
        if st["failing"]:
            last = st["last_error"] or {}
            detail = "не уходят заказов: %d; последний — №%s: %s" % (st["failing"], last.get("order_id", "?"), last.get("error") or "без причины")
            return [{"level": "bad", "title": "Google-таблица заказов", "detail": detail, "href": "/connections/sheet"}]
        return [{"level": "ok", "title": "Google-таблица заказов", "detail": "заказов в таблице: %d, ошибок нет" % st["orders"],
                 "href": "/connections/sheet"}]

    def site():
        pending, failed = conn.execute("SELECT COALESCE(SUM(status = 'pending'), 0), COALESCE(SUM(status = 'failed'), 0) FROM site_outbox").fetchone()
        total = conn.execute("SELECT COUNT(*) FROM site_outbox").fetchone()[0]
        if not total:
            return []
        last = conn.execute("SELECT last_error, done_at FROM site_outbox WHERE status = 'failed' ORDER BY id DESC LIMIT 1").fetchone()
        if failed:
            detail = "не доставлено событий: %d; последнее %s: %s" % (failed, _utc_text(last[1]) or "—", last[0] or "без причины")
            return [{"level": "bad", "title": "Передача на сайт", "detail": detail, "href": "/connections/site"}]
        return [{"level": "warn" if pending > 20 else "ok", "title": "Передача на сайт",
                 "detail": "ошибок нет" + ("; в очереди: %d" % pending if pending else ""), "href": "/connections/site"}]

    def server():
        from flask import request
        return [proxy_row(int(app.config.get("TRUST_PROXY", 0) or 0), request.remote_addr or "", request.headers)]

    part("Внешние сервисы", services)
    part("Поставщики и справочник", suppliers)
    part("Чаты Авито", chats)
    part("Google-таблица", sheet)
    part("Сайт", site)
    part("Сервер панели", server)
    return groups


def journal(conn, utc_now: datetime, only_fail: bool = False) -> List[dict]:
    """The events of the last JOURNAL_DAYS days, newest first: [{at (UTC iso), action, detail, fail}]."""
    since = (utc_now - timedelta(days=JOURNAL_DAYS)).isoformat(timespec="seconds")
    actions = FAIL_ACTIONS if only_fail else JOURNAL_ACTIONS
    rows = conn.execute("SELECT at, author, action, detail FROM audit WHERE action IN (%s) AND at >= ? ORDER BY id DESC LIMIT ?"
                        % ",".join("?" for _ in actions), list(actions) + [since, JOURNAL_LIMIT]).fetchall()
    out = []
    for at, author, action, detail in rows:
        try:
            data = json.loads(detail)
        except ValueError:
            data = {}
        out.append({"at": at, "author": author, "action": action, "detail": data if isinstance(data, dict) else {},
                    "fail": action in FAIL_ACTIONS})
    return out
