"""Orders: a configurable pipeline of stages and the cards that move through it. No outgoing messages here."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

from .amounts import parse_amount
from . import calc_terms, economics, order_alerts, sales as sales_store


class OrderError(ValueError):
    pass


class OpenOrderExists(OrderError):
    """A new order refused: the client's phone has an open order (the owner 2026-10-27: a second open order on one phone is forbidden).
    `order_id`: that order, for a link to it."""

    def __init__(self, order_id: int):
        super().__init__("У клиента уже есть открытый заказ №%d — откройте его." % order_id)
        self.order_id = order_id


KINDS = ("open", "won", "lost", "closed")
KIND_NAMES = {"open": "обычный", "won": "успешный", "lost": "отказ", "closed": "завершающий"}
DEFAULT_STAGES = (
    ("new", "Новый заказ", "#7F56D9", "open"), ("talk", "Переговоры", "#2E90FA", "open"), ("wait", "Ожидает наличие", "#0BA5EC", "open"),
    ("placed", "Заказ оформлен", "#F79009", "open"), ("moving", "Едет на точку", "#EF6820", "open"),
    ("at_point", "На точке, ждём клиента", "#17B26A", "open"), ("shipped", "Отправлен в ТК", "#0E9384", "won"), ("oth", "На ОТХ", "#667085", "open"),
    ("return_agree", "Согласование возврата", "#B54708", "open"), ("return_given", "На возврат", "#DC6803", "open"),
    ("done", "Выполнено", "#079455", "won"), ("cancel", "Отмена", "#D92D20", "lost"), ("return", "Вернули поставщику", "#B54708", "closed"))
# the owner 2026-11-03: the names of the stages before it (code: old default). A stage still called so is renamed once (rename_default_stages)
OLD_NAMES_2026_11_03 = {"moving": "Перемещение на точку", "at_point": "Товар на точке", "shipped": "Отправлен", "cancel": "Отмена / невыкуп",
                        "return": "Возврат"}
RENAMED_KEY = "stage_names_2026_11_03"          # app_state: the renaming was done (an owner's later name equal to an old one is never touched)
# «Отмена» and «Отказ/невыкуп» are one stage with the reason (the owner 2026-10-29); the reason is a text of cancel_reason
# «точка не передала статус» (the owner 2026-11-27): the tyres came, the point did not pass the status, the client cancelled after waiting —
# the point is not paid for the arrival (point_arrival.no_status), the client gets no mark of a refusal
NO_STATUS = "точка не передала статус"
CANCEL_KINDS = ("отменил клиент", "не выкупил", "отказ клиента", NO_STATUS, "другое")     # «отказ клиента»: the tyres went to «На ОТХ» (oth_storage, 2026-11-10)
NOT_BOUGHT = "не выкупил"
# the panel's own cancels, no refusal of the client (a merge, its undoing, the tyres back to an order, «Нет» of the waiting list)
_OWN_CANCELS = ("другое: объединён в заказ", "другое: разъединён на заказы", "другое: возвращено в заказ", "другое: клиент отказался от ожидания")


REFUSED_KINDS = ("отказ клиента", NOT_BOUGHT)


def client_refused(reason) -> bool:
    """The reasons «отказ клиента» (also «Отказ клиента на точке: …» of a record of storage) and «не выкупил», marked by the office or the
    point: the owner 2026-11-28 — the client refused the tyres already ordered, «Н» of the Google table and «Неблагонадёжный» always,
    whether the tyres came or not. Only the mark: no money."""
    return " ".join(str(reason or "").split()).casefold().startswith(REFUSED_KINDS)


def _closes_not_bought(conn, card: dict, code: str, reason) -> bool:
    """The move closes the order as «Н» of the Google table (the owner 2026-11-28: «Неблагонадёжный» for «Н», never for «О»): to «На ОТХ»,
    or to «Отмена» with the tyres come (order_sheet.tyres_came) or with the reason «отказ клиента» (client_refused) — from a stage before
    both, not by the panel's own cancels."""
    was = card["stage"].get("code")
    if was == "cancel" or was in RETURN_STAGES or code not in ("cancel", "oth"):
        return False
    if " ".join(str(reason or "").split()).casefold().startswith(_OWN_CANCELS):
        return False
    from . import order_sheet
    return code == "oth" or client_refused(reason) or order_sheet.tyres_came(conn, int(card["id"]))


OLD_CANCEL_NAME = "Отмена"                      # the name of «cancel» before the merge: renamed only while the owner kept it
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
STAGE_FIELDS = "id, code, name, color, position, kind, hint, limit_hours, on_board, pipeline_id, role"
DEFAULT_PIPELINE = 1                            # «Воронка 1»: the funnel of every order made before the funnels (store._migrate_stage_roles)
OFF_BOARD = ("cancel", "return")                # the owner 2026-11-03: «Отмена» and «Вернули поставщику» have no column on the board by default
BOARD_KEY = "stage_board_2026_11_03"            # app_state: OFF_BOARD were taken off the board of an existing pipeline (once)


DEFAULT_RESPONSIBLE_KEY = "orders_default_responsible"


ACTING_MARK = " за точку «"       # the author of the owner or the partner working as a point (panel/common.as_point_author): never a login
ACTING_MARKS = (ACTING_MARK, " за клиента «", " за водителя «")     # «Работать как …» (2026-12-20): the same of a B2B client and of a driver


def acting(author) -> bool:
    """The author is the owner or the partner working as a point, a client or a driver («<name> за клиента «X»»): no login."""
    return any(mark in (author or "") for mark in ACTING_MARKS)



def default_responsible(conn) -> str:
    """Who answers for the orders the robot makes (from the chats) until a manager is named: set by the owner, empty = whoever made the card."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (DEFAULT_RESPONSIBLE_KEY,)).fetchone()
    return row[0] if row else ""


def responsible_gone(conn, login) -> str:
    """Why the responsible `login` of an earlier order may not answer for a new one: "off" — a panel user switched off (not deleted),
    "removed" — a panel user deleted (users.remove_user writes «user_removed» to the audit); "" — anybody else (a working user, a name that
    never was a user)."""
    login = str(login or "").strip().lower()
    if not login:
        return ""
    row = conn.execute("SELECT COALESCE(r.active, 1) FROM panel_user u LEFT JOIN panel_user_role r ON r.login = u.login WHERE u.login = ?",
                       (login,)).fetchone()
    if row is not None:
        return "" if row[0] else "off"
    gone = conn.execute("SELECT 1 FROM audit WHERE action = 'user_removed' AND json_extract(detail, '$.login') = ? LIMIT 1", (login,)).fetchone()
    return "removed" if gone else ""


def inherit_responsible(conn, login, author: str) -> str:
    """The responsible a new order made from an earlier one takes (the owner 2026-11-26): the earlier order's `login`, unless that user is
    switched off or deleted (responsible_gone) — then the one who makes it, if an office person (order_alerts.people_kinds «staff»), else ''
    (the usual rule of an order without its responsible)."""
    login = str(login or "").strip()
    if not responsible_gone(conn, login):
        return login
    who = str(author or "").strip()
    return who if who and order_alerts.people_kinds(conn).get(who) == "staff" else ""


def set_default_responsible(conn, login) -> None:
    login = _single(login, 60, "Ответственный по умолчанию")
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (DEFAULT_RESPONSIBLE_KEY, login))
    conn.commit()


def stage_name(conn, code) -> str:
    """The current name of the stage `code` (the owner may rename it), else its default name: for the texts that name a stage. The stage of
    «Воронка 1» first (the texts named it before the funnels)."""
    row = conn.execute("SELECT name FROM order_stage WHERE code = ? ORDER BY pipeline_id != ?, pipeline_id, position, id LIMIT 1",
                       (code, DEFAULT_PIPELINE)).fetchone()
    if row:
        return row[0]
    return next((d[1] for d in DEFAULT_STAGES + (FROM_POINT,) if d[0] == code), code)


def rename_default_stages(conn, now: str) -> List[str]:
    """Once (RENAMED_KEY), in one IMMEDIATE transaction: each stage of OLD_NAMES_2026_11_03 still called by its old default name gets the new
    default name, a record of the journal of actions each; a name the owner gave is kept. The owner's templates that still name an old stage
    are not rewritten: their ids go to the log and the journal as a warning. Returns the codes renamed."""
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (RENAMED_KEY,)).fetchone():
        return []
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (RENAMED_KEY,)).fetchone():     # another process was first
            conn.rollback()
            return []
        renamed = []
        for code, old in OLD_NAMES_2026_11_03.items():
            new = next(d[1] for d in DEFAULT_STAGES if d[0] == code)
            if conn.execute("UPDATE order_stage SET name = ? WHERE code = ? AND name = ?", (new, code, old)).rowcount:
                renamed.append(code)
                conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, "system", "stage_renamed", json.dumps(
                    {"stage": code, "from": old, "to": new}, ensure_ascii=False)))
        found = old_name_templates(conn)
        if found:
            logging.getLogger(__name__).warning("templates still naming old stages: %s", ", ".join(str(t["id"]) for t in found))
            conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, "system", "stage_names_templates", json.dumps(
                {"templates": found}, ensure_ascii=False)))
        conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (RENAMED_KEY, now))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return renamed


def hide_default_off_board(conn, now: str) -> None:
    """Once (BOARD_KEY): the stages OFF_BOARD of an existing pipeline get «Показывать на доске» off, a record of the journal of actions each;
    the others stay as they are. One IMMEDIATE transaction (a second process finds the key)."""
    if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (BOARD_KEY,)).fetchone():
        return
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM app_state WHERE key = ?", (BOARD_KEY,)).fetchone():
            conn.rollback()
            return
        for code in OFF_BOARD:
            if conn.execute("UPDATE order_stage SET on_board = 0 WHERE code = ? AND on_board = 1", (code,)).rowcount:
                conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, "system", "stage_off_board", json.dumps(
                    {"stage": code, "name": stage_name(conn, code)}, ensure_ascii=False)))
        conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?)", (BOARD_KEY, now))
    except Exception:
        conn.rollback()
        raise
    conn.commit()


def set_on_board(conn, stage_id, on: bool) -> None:
    """«Показывать на доске» of a stage: off — no column on the board; its orders stay in «Список», the search, the filter «Этап» and their links."""
    get_stage(conn, stage_id)
    conn.execute("UPDATE order_stage SET on_board = ? WHERE id = ?", (1 if on else 0, stage_id))
    conn.commit()


def old_name_templates(conn) -> List[dict]:
    """The owner's message templates whose text names an old stage (in «», or a name of several words as it is): [{id, name, stages}]."""
    found = []
    for tid, name, body in conn.execute("SELECT id, name, body FROM order_template ORDER BY id").fetchall():
        hits = [old for old in OLD_NAMES_2026_11_03.values() if "«%s»" % old in (body or "") or (" " in old and old in (body or ""))]
        if hits:
            found.append({"id": tid, "name": name, "stages": hits})
    return found


def _stage_dict(row) -> dict:
    return dict(zip(("id", "code", "name", "color", "position", "kind", "hint", "limit_hours", "on_board", "pipeline_id", "role"), row))


def ensure_pipeline(conn, now: str) -> None:
    """The owner's default stages, created once (when there is none)."""
    if not conn.execute("SELECT COUNT(*) FROM order_stage").fetchone()[0]:
        for position, (code, name, color, kind) in enumerate(DEFAULT_STAGES):
            conn.execute("INSERT INTO order_stage (code, name, color, position, kind, on_board) VALUES (?,?,?,?,?,?)",
                         (code, name, color, position, kind, 0 if code in OFF_BOARD else 1))
        conn.commit()
    _ensure_wait_stage(conn)
    _merge_refused_stage(conn, now)
    _ensure_return_given_stage(conn)
    _ensure_return_agree_stage(conn)
    _ensure_shipped_stage(conn)


def _ensure_wait_stage(conn) -> None:
    """A pipeline made before «Ожидает наличие» existed gets it once, right after «Переговоры» (a system stage: it cannot be deleted, so it never comes back)."""
    if conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = 'wait'").fetchone():
        return
    talk = conn.execute("SELECT position FROM order_stage WHERE pipeline_id = 1 AND code = 'talk'").fetchone()
    at = (talk[0] + 1) if talk else (conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM order_stage WHERE pipeline_id = 1").fetchone()[0])
    code, name, color, kind = next(d for d in DEFAULT_STAGES if d[0] == "wait")
    cur = conn.execute("INSERT INTO order_stage (code, name, color, position, kind) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = 'wait')",
                       (code, name, color, at, kind))                  # one statement: a second request at the same moment adds nothing and shifts nothing
    if cur.rowcount == 1:
        conn.execute("UPDATE order_stage SET position = position + 1 WHERE pipeline_id = 1 AND position >= ? AND code != 'wait'", (at,))
    conn.commit()


def _merge_refused_stage(conn, now: str) -> None:
    """«Отказ/невыкуп» (code refused) joins «Отмена» (the owner 2026-10-29: one stage «Отмена / невыкуп» with the reason). Once, in one IMMEDIATE
    transaction (a second request finds nothing to do): its orders go to «cancel» with the reason «не выкупил» (a reason of their own stays after
    it), their time on the stage kept, a record in each journal; its tasks, the commands and the moves of rules pointing to it point to «cancel»;
    its own rules come over switched off (a message of «невыкуп» must not go on an ordinary cancel; the owner switches them on); the stage goes.
    «cancel» is renamed «Отмена / невыкуп» only while it is still called «Отмена». A pipeline without «cancel»: «refused» becomes it."""
    if not conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = 'refused'").fetchone():
        return
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        refused = conn.execute("SELECT id FROM order_stage WHERE pipeline_id = 1 AND code = 'refused'").fetchone()
        if refused is None:                                     # another request merged it meanwhile
            conn.rollback()
            return
        old = refused[0]
        cancel = conn.execute("SELECT id, name FROM order_stage WHERE pipeline_id = 1 AND code = 'cancel'").fetchone()
        name = next(d[1] for d in DEFAULT_STAGES if d[0] == "cancel")
        if cancel is None:
            conn.execute("UPDATE order_stage SET code = 'cancel', name = ? WHERE id = ?", (name, old))
            conn.commit()
            return
        new = cancel[0]
        for card_id, reason in conn.execute("SELECT id, cancel_reason FROM order_card WHERE stage_id = ?", (old,)).fetchall():
            text = NOT_BOUGHT + (": " + reason if reason and reason.strip() != NOT_BOUGHT else "")
            conn.execute("UPDATE order_card SET stage_id = ?, cancel_reason = ? WHERE id = ?", (new, text[:300], card_id))
            add_event(conn, card_id, now, "система", "stage", "Этап «Отказ/невыкуп» объединён с отменой: заказ в «%s», причина «%s»."
                      % (name if cancel[1] == OLD_CANCEL_NAME else cancel[1], text[:300]), level="grey")
        conn.execute("UPDATE order_task SET stage_id = ? WHERE stage_id = ?", (new, old))
        # a move into «Отказ/невыкуп» went without a reason; into «cancel» it needs one: such a rule comes switched off (the owner looks at it)
        conn.execute("UPDATE order_rule SET arg = ?, enabled = 0 WHERE action = 'move' AND arg = ?", (str(new), str(old)))
        conn.execute("UPDATE order_rule SET stage_id = ?, enabled = 0 WHERE stage_id = ?", (new, old))
        for (command,) in conn.execute("SELECT id FROM order_command WHERE to_stage_id = ? AND stage_id != ?", (old, new)).fetchall():
            conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, '1')", (MERGED_COMMAND_KEY % command,))   # order_manager: «не выкупил»
        conn.execute("UPDATE order_command SET to_stage_id = ? WHERE to_stage_id = ?", (new, old))
        conn.execute("DELETE FROM order_command WHERE stage_id = ? AND word IN (SELECT word FROM order_command WHERE stage_id = ?)", (old, new))
        conn.execute("UPDATE order_command SET stage_id = ? WHERE stage_id = ?", (new, old))
        conn.execute("DELETE FROM order_command WHERE stage_id = ? AND to_stage_id = ?", (new, new))     # «cancel → refused»: a move to itself
        conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (MERGED_KEY % old, str(new)))      # trash: a deleted order of it comes back here
        conn.execute("DELETE FROM order_stage WHERE id = ?", (old,))
        if cancel[1] == OLD_CANCEL_NAME:
            conn.execute("UPDATE order_stage SET name = ? WHERE id = ?", (name, new))
        for position, sid in enumerate(r[0] for r in conn.execute("SELECT id FROM order_stage WHERE pipeline_id = 1 ORDER BY position, id").fetchall()):
            conn.execute("UPDATE order_stage SET position = ? WHERE id = ?", (position, sid))
    except Exception:
        conn.rollback()
        raise
    conn.commit()


MERGED_KEY = "stage_merged_%d"                  # app_state: the stage an old stage was merged into (trash.restore)
MERGED_COMMAND_KEY = "command_was_refused_%d"     # app_state: a word of the points that led to «Отказ/невыкуп» (its move gives «не выкупил»)


def merged_command(conn, command_id) -> bool:
    return conn.execute("SELECT 1 FROM app_state WHERE key = ?", (MERGED_COMMAND_KEY % int(command_id),)).fetchone() is not None


def merged_into(conn, stage_id) -> Optional[int]:
    """The stage `stage_id` (gone) was merged into, or None."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (MERGED_KEY % int(stage_id),)).fetchone()
    return int(row[0]) if row and str(row[0]).isdigit() else None


def cancel_reason_of(kind, text) -> str:
    """The reason of «Отмена / невыкуп» from its choice and its text: «отменил клиент», «не выкупил» (the text after them, if any),
    «другое: …» (the text is needed). OrderError for a choice not of CANCEL_KINDS or «другое» without a text."""
    kind, text = str(kind or "").strip(), " ".join(str(text or "").split())
    if kind not in CANCEL_KINDS:
        raise OrderError("Причина отмены: отменил клиент, не выкупил, отказ клиента, точка не передала статус или другое.")
    if kind == "другое" and not text:
        raise OrderError("Причина отмены «другое»: напишите, что случилось.")
    return (kind + (": " + text if text else ""))[:300]

RETURN_AGREE = "return_agree"
RETURN_GIVEN = "return_given"
RETURN_STAGES = ("oth", RETURN_AGREE, RETURN_GIVEN)
NO_CLIENT = "клиента нет"


def unlinked_orders(conn, ids: Optional[Iterable[int]] = None) -> set:
    """The orders the lists show without their client (the owner 2026-11-09): on «На ОТХ» and «На возврат», and in «Вернули поставщику»
    after them (order_oth.detach: the client is unlinked, the journal keeps who it was). The look only: client_name stays in the order.
    `ids`: only these are looked at."""
    sql = ("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE (s.code IN ('oth', ?, ?) "
           "OR (s.code = 'return' AND c.id IN (SELECT order_id FROM order_oth_client)))")
    args: list = [RETURN_AGREE, RETURN_GIVEN]
    if ids is not None:
        ids = [int(i) for i in ids]
        if not ids:
            return set()
        sql += " AND c.id IN (%s)" % ",".join("?" * len(ids))
        args += ids
    return {r[0] for r in conn.execute(sql, args)}


def _ensure_return_given_stage(conn) -> None:
    """A pipeline made before «На возврат» existed (the owner 2026-10-29, «Возврат передан» then; 2026-11-03: the tyres of «На ОТХ» the
    point keeps for the return, order_oth) gets it once, right after «На ОТХ» (one statement, like «Ожидает наличие»). An open stage: the act
    МХ-3 closes the order in «Вернули поставщику»."""
    if conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?", (RETURN_GIVEN,)).fetchone():
        return
    oth = conn.execute("SELECT position FROM order_stage WHERE pipeline_id = 1 AND code = 'oth'").fetchone()
    at = (oth[0] + 1) if oth else (conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM order_stage WHERE pipeline_id = 1").fetchone()[0])
    code, name, color, kind = next(d for d in DEFAULT_STAGES if d[0] == RETURN_GIVEN)
    cur = conn.execute("INSERT INTO order_stage (code, name, color, position, kind) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?)",
                       (code, name, color, at, kind, code))
    if cur.rowcount == 1:                                       # the owner's own stages have no code: «code != …» alone would skip them
        conn.execute("UPDATE order_stage SET position = position + 1 WHERE pipeline_id = 1 AND position >= ? AND (code IS NULL OR code != ?)", (at, code))
    conn.commit()


def _ensure_return_agree_stage(conn) -> None:
    """Add the agreement column after OTH to an existing pipeline, preserving custom stage names and order."""
    if conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?", (RETURN_AGREE,)).fetchone():
        return
    oth = conn.execute("SELECT position FROM order_stage WHERE pipeline_id = 1 AND code = 'oth'").fetchone()
    at = oth[0] + 1 if oth else conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM order_stage WHERE pipeline_id = 1").fetchone()[0]
    code, name, color, kind = next(d for d in DEFAULT_STAGES if d[0] == RETURN_AGREE)
    cur = conn.execute("INSERT INTO order_stage (code, name, color, position, kind) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?)",
                       (code, name, color, at, kind, code))
    if cur.rowcount == 1:
        conn.execute("UPDATE order_stage SET position = position + 1 WHERE pipeline_id = 1 AND position >= ? AND (code IS NULL OR code != ?)", (at, code))
    conn.commit()


SHIPPED = "shipped"


def _ensure_shipped_stage(conn) -> None:
    """A pipeline made before «Отправлен» existed (the owner 2026-11-02: an order to another city, handed by the point to the courier of the
    transport company) gets it once, right after «Товар на точке» (one statement, like «Ожидает наличие»). A successful stage («won»): the
    order is done for the sales, the reports and the Google table, as «Выполнено»."""
    if conn.execute("SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?", (SHIPPED,)).fetchone():
        return
    here = conn.execute("SELECT position FROM order_stage WHERE pipeline_id = 1 AND code = 'at_point'").fetchone()
    at = (here[0] + 1) if here else (conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM order_stage WHERE pipeline_id = 1").fetchone()[0])
    code, name, color, kind = next(d for d in DEFAULT_STAGES if d[0] == SHIPPED)
    cur = conn.execute("INSERT INTO order_stage (code, name, color, position, kind) SELECT ?,?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?)",
                       (code, name, color, at, kind, code))
    if cur.rowcount == 1:
        conn.execute("UPDATE order_stage SET position = position + 1 WHERE pipeline_id = 1 AND position >= ? AND (code IS NULL OR code != ?)", (at, code))
    conn.commit()


FROM_POINT = ("from_point", "Передано с точки", "#9E77ED", "open")    # a client handed over by a point (order_manager.handoff)


def ensure_from_point_stage(conn) -> dict:
    """The system stage of the clients the points hand over: first, right before «Новый заказ» (the owner 2026-10-23; the quick add of the
    board stays with «Новый заказ», where _first_stage makes the orders), made once when the first client comes (one statement, like
    «Ожидает наличие»: two requests at once add one). The other stages and the cards are not touched except for their order."""
    code, name, color, kind = FROM_POINT
    new = conn.execute("SELECT position FROM order_stage WHERE pipeline_id = 1 AND code = 'new'").fetchone()
    at = new[0] if new else 0
    cur = conn.execute("INSERT INTO order_stage (code, name, color, position, kind) SELECT ?,?,?,?,? WHERE NOT EXISTS "
                       "(SELECT 1 FROM order_stage WHERE pipeline_id = 1 AND code = ?)", (code, name, color, at, kind, code))
    if cur.rowcount == 1:                                       # the owner's own stages have no code: «code != …» alone would skip them
        conn.execute("UPDATE order_stage SET position = position + 1 WHERE pipeline_id = 1 AND position >= ? AND (code IS NULL OR code != ?)", (at, code))
    conn.commit()
    return _stage_dict(conn.execute("SELECT %s FROM order_stage WHERE pipeline_id = 1 AND code = ?" % STAGE_FIELDS, (code,)).fetchone())


def list_stages(conn, pipeline_id: int = DEFAULT_PIPELINE) -> List[dict]:
    """The stages of one funnel in their order («Воронка 1» by default: what the code saw before the funnels)."""
    return [_stage_dict(r) for r in conn.execute("SELECT %s FROM order_stage WHERE pipeline_id = ? ORDER BY position, id" % STAGE_FIELDS,
                                                 (int(pipeline_id),))]


def all_stages(conn) -> List[dict]:
    """Every stage of every funnel («Воронка 1» first): for the maps by the stage's id (an order of any funnel is found in them)."""
    return [_stage_dict(r) for r in conn.execute("SELECT %s FROM order_stage ORDER BY pipeline_id != ?, pipeline_id, position, id"
                                                 % STAGE_FIELDS, (DEFAULT_PIPELINE,))]


def role_stage(conn, role: str, card: Optional[dict] = None, pipeline_id: Optional[int] = None) -> Optional[dict]:
    """The stage of the role `role` in the funnel of `card` (or `pipeline_id`); a funnel without it — the stage of «Воронка 1» (as before
    the funnels); None: no such stage at all. The moves of the code to a stage of a meaning (done, oth, cancel…) go through it."""
    if pipeline_id is None and card is not None:
        pipeline_id = (card.get("stage") or {}).get("pipeline_id") or card.get("pipeline_id")
    pipeline_id = int(pipeline_id or DEFAULT_PIPELINE)
    row = conn.execute("SELECT %s FROM order_stage WHERE role = ? AND pipeline_id IN (?, ?) ORDER BY pipeline_id != ?, position, id LIMIT 1"
                       % STAGE_FIELDS, (role, pipeline_id, DEFAULT_PIPELINE, pipeline_id)).fetchone()
    return _stage_dict(row) if row else None


# «Роль этапа» (the owner 2026-12-01): what the system does on a stage, whatever its name and funnel. A stage without a role is «обычный»:
# nothing of the money, the points or the Google table looks at it. The role is the stage's code (store._migrate_stage_roles: always equal).
ROLES = {
    "from_point": ("Передано с точки", "Сюда приходят клиенты, которых передала точка (бонус точке за передачу)."),
    "new": ("Новый заказ", "Первый этап: сюда попадают новые заказы; пустые заказы отсюда убирает «Удалить пустые заказы»."),
    "talk": ("Переговоры", "Обычный этап переговоров; пустой можно удалить."),
    "wait": ("Ожидает наличие", "Лист ожидания: предложения клиенту, когда появились шины или аналоги."),
    "placed": ("Заказ оформлен", "Заказ оформлен у поставщика: с этого этапа заказ попадает в Google-таблицу."),
    "moving": ("Едет на точку", "Шины едут: напоминания точке «отметьте приезд», задача офису при просрочке доставки."),
    "at_point": ("На точке", "Шины приехали на точку: от приезда считается выплата точке (75 ₽ за шину по итогу); после приезда отказ — «Невыкуп» (Н), а не «Отмена» (О)."),
    "shipped": ("Отправлен в ТК", "Успешный итог, как «Выполнено»: продажа, выплата точке, строка таблицы."),
    "oth": ("На ОТХ", "Шины остались на хранении у точки: запись ОТХ, продажа с ОТХ, срок хранения, «Н» в таблице."),
    "return_agree": ("Согласование возврата", "Возврат поставщику ждёт согласования."),
    "return_given": ("На возврат", "Точка отдаёт шины на возврат (акт МХ-3)."),
    "done": ("Выполнено", "Успешный итог: продажа, выплата точке по итогу цепочки, строка таблицы."),
    "cancel": ("Отмена", "Отмена (О) или невыкуп (Н) с причиной; выплата точке — по правилу приезда."),
    "return": ("Вернули поставщику", "Итог возврата: выплата точке по итогу цепочки, закрытие записи ОТХ."),
}
NO_ROLE = ("Обычный этап", "Свой этап без роли: деньги, точки и таблица его не видят; работают только его порядок и правила этапа.")
PIPELINE_ROLES = tuple(d[0] for d in DEFAULT_STAGES)     # every new funnel has them all: no automatic move of the code is left without its stage


def role_info(role) -> tuple:
    """(name, what depends on it) of a role, for «?» of «Воронки и этапы»."""
    return ROLES.get(str(role or ""), NO_ROLE)


def list_pipelines(conn) -> List[dict]:
    rows = conn.execute("SELECT p.id, p.name, p.position, (SELECT COUNT(*) FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                        "WHERE s.pipeline_id = p.id) FROM order_pipeline p ORDER BY p.position, p.id").fetchall()
    return [{"id": r[0], "name": r[1], "position": r[2], "orders": r[3], "default": r[0] == DEFAULT_PIPELINE} for r in rows]


def get_pipeline(conn, pipeline_id) -> dict:
    try:
        wanted = int(pipeline_id)
    except (TypeError, ValueError):
        wanted = None
    found = next((p for p in list_pipelines(conn) if p["id"] == wanted), None)
    if found is None:
        raise OrderError("Такой воронки нет.")
    return found


def _pipeline_name(conn, name, besides: Optional[int] = None) -> str:
    name = " ".join(str(name or "").split())
    if not name or len(name) > 60:
        raise OrderError("Название воронки: от 1 до 60 знаков.")
    if any(other.casefold() == name.casefold() for (other,) in conn.execute("SELECT name FROM order_pipeline WHERE id IS NOT ?", (besides,))):
        raise OrderError("Воронка с таким названием уже есть.")
    return name


def create_pipeline(conn, name, now: str, names: Optional[Dict[str, str]] = None) -> int:
    """A new funnel (the owner 2026-12-01): every system role of «Воронка 1» comes with it (its name, colour, type, hint, limit, «на доске»;
    `names` {role: name}: the owner's names), so every automatic move of an order of it has its stage; the own stages are added after.
    The roles drive the money and the table, never the funnel."""
    name = _pipeline_name(conn, name)
    names = {k: v for k, v in (names or {}).items() if str(v or "").strip()}
    ensure_pipeline(conn, now)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        position = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM order_pipeline").fetchone()[0]
        pid = conn.execute("INSERT INTO order_pipeline (name, position, created_at) VALUES (?,?,?)", (name, position, now)).lastrowid
        base = {s["role"]: s for s in list_stages(conn) if s["role"]}
        for at, role in enumerate(r for r in PIPELINE_ROLES if r in base or r != "talk"):     # «Переговоры» only if «Воронка 1» kept it
            src = base.get(role)
            default = next(d for d in DEFAULT_STAGES if d[0] == role)
            title = " ".join(str(names.get(role) or (src["name"] if src else default[1])).split())
            _check_stage(title, "#7F56D9", "open", "", 0)
            _check_name_role(conn, title, role)
            conn.execute("INSERT INTO order_stage (pipeline_id, code, name, color, position, kind, hint, limit_hours, on_board) "
                         "VALUES (?,?,?,?,?,?,?,?,?)",
                         (pid, role, title, src["color"] if src else default[2], at, src["kind"] if src else default[3],
                          src["hint"] if src else "", src["limit_hours"] if src else 0,
                          src["on_board"] if src else (0 if role in OFF_BOARD else 1)))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                     (now, "system", "pipeline_created", json.dumps({"id": pid, "name": name}, ensure_ascii=False)))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return pid


def rename_pipeline(conn, pipeline_id, name) -> None:
    found = get_pipeline(conn, pipeline_id)
    conn.execute("UPDATE order_pipeline SET name = ? WHERE id = ?", (_pipeline_name(conn, name, found["id"]), found["id"]))
    conn.commit()


def delete_pipeline(conn, pipeline_id) -> None:
    """An empty funnel goes with its stages, their rules and commands; «Воронка 1» stays always. An order in it (or a deleted one of it,
    which could come back) blocks it."""
    found = get_pipeline(conn, pipeline_id)
    if found["default"]:
        raise OrderError("«Воронку 1» удалить нельзя.")
    if found["orders"]:
        raise OrderError("В воронке есть заказы: сначала перенесите их в другую воронку.")
    ids = [r[0] for r in conn.execute("SELECT id FROM order_stage WHERE pipeline_id = ?", (found["id"],))]
    for (data,) in conn.execute("SELECT data FROM deleted_record WHERE kind = 'order' AND COALESCE(restored_at, '') = ''").fetchall():
        try:
            stage_id = (json.loads(data).get("card") or {}).get("stage_id")
        except (ValueError, AttributeError):
            continue
        if stage_id in ids:
            raise OrderError("В «Удалённых» есть заказы этой воронки: их можно восстановить — сначала удалите их навсегда или восстановите и перенесите.")
    marks = ",".join("?" * len(ids))
    if ids and (conn.execute("SELECT 1 FROM order_rule WHERE action = 'move' AND arg IN (%s) AND stage_id NOT IN (%s)" % (marks, marks),
                             [str(i) for i in ids] + ids).fetchone()
                or conn.execute("SELECT 1 FROM order_command WHERE to_stage_id IN (%s) AND stage_id NOT IN (%s)" % (marks, marks),
                                ids + ids).fetchone()):
        raise OrderError("На этапы воронки ссылаются правила или команды других воронок: сначала уберите их.")
    if ids:
        conn.execute("DELETE FROM order_rule WHERE stage_id IN (%s)" % marks, ids)
        conn.execute("DELETE FROM order_command WHERE stage_id IN (%s)" % marks, ids)
        conn.execute("DELETE FROM order_stage WHERE id IN (%s)" % marks, ids)
    conn.execute("DELETE FROM order_pipeline WHERE id = ?", (found["id"],))
    conn.commit()


def _check_name_role(conn, name: str, role: str, stage_id: Optional[int] = None) -> None:
    """The name of a stage is not the name of a stage of another role in any funnel: the journal of the orders names the stages, and the
    arrivals and the reports of before read it by the name (point_arrival, analytics)."""
    for other_role, other_name in conn.execute("SELECT role, name FROM order_stage WHERE id IS NOT ?", (stage_id,)).fetchall():
        if (other_role or "") != (role or "") and " ".join(str(other_name).split()).casefold() == name.casefold():
            raise OrderError("Название «%s» уже у этапа с другой ролью («%s»): журнал заказов их спутает — выберите другое."
                             % (name, role_info(other_role)[0]))


def get_stage(conn, stage_id) -> dict:
    row = conn.execute("SELECT %s FROM order_stage WHERE id = ?" % STAGE_FIELDS, (stage_id,)).fetchone()
    if row is None:
        raise OrderError("Такого этапа нет.")
    return _stage_dict(row)


def _check_stage(name, color, kind, hint, limit_hours):
    name = " ".join(str(name or "").split())
    if not name or len(name) > 60:
        raise OrderError("Название этапа: от 1 до 60 знаков.")
    if not COLOR.match(str(color or "")):
        raise OrderError("Цвет этапа: шестнадцатеричный код вида #7F56D9.")
    if kind not in KINDS:
        raise OrderError("Тип этапа: обычный, успешный, отказ или завершающий.")
    hint = str(hint or "").strip()
    if len(hint) > 300:
        raise OrderError("Подсказка этапа не длиннее 300 знаков.")
    try:
        limit = int(limit_hours or 0)
    except (TypeError, ValueError):
        raise OrderError("Срок на этапе: целое число часов.")
    if not 0 <= limit <= 24 * 365:
        raise OrderError("Срок на этапе: от 0 до 8760 часов (0 — без срока).")
    return name, str(color).upper(), kind, hint, limit


def add_stage(conn, name, color, kind, hint, limit_hours, pipeline_id: int = DEFAULT_PIPELINE) -> int:
    """An own stage (no role: «обычный этап») at the end of the funnel `pipeline_id`."""
    name, color, kind, hint, limit = _check_stage(name, color, kind, hint, limit_hours)
    pipeline_id = get_pipeline(conn, pipeline_id)["id"]
    _check_name_role(conn, name, "")
    last = conn.execute("SELECT COALESCE(MAX(position), -1) FROM order_stage WHERE pipeline_id = ?", (pipeline_id,)).fetchone()[0]
    cur = conn.execute("INSERT INTO order_stage (pipeline_id, name, color, position, kind, hint, limit_hours) VALUES (?,?,?,?,?,?,?)",
                       (pipeline_id, name, color, last + 1, kind, hint, limit))
    conn.commit()
    return cur.lastrowid


def update_stage(conn, stage_id, name, color, kind, hint, limit_hours) -> None:
    old = get_stage(conn, stage_id)
    name, color, kind, hint, limit = _check_stage(name, color, kind, hint, limit_hours)
    if old["code"] and kind != old["kind"]:
        raise OrderError("Тип системного этапа менять нельзя: от него зависят правила (продажа, отмена, возврат).")
    if name.casefold() != " ".join(str(old["name"]).split()).casefold():       # a name kept as it was is never refused
        _check_name_role(conn, name, old["role"], old["id"])
    conn.execute("UPDATE order_stage SET name = ?, color = ?, kind = ?, hint = ?, limit_hours = ? WHERE id = ?",
                 (name, color, kind, hint, limit, stage_id))
    conn.commit()


def shift_stage(conn, stage_id, direction: int) -> None:
    """Move one stage up (-1) or down (+1); at the edge nothing happens. Positions stay 0..n-1."""
    ids = [s["id"] for s in list_stages(conn, get_stage(conn, stage_id)["pipeline_id"])]
    if stage_id not in ids:
        raise OrderError("Такого этапа нет.")
    index = ids.index(stage_id)
    other = index + (1 if direction > 0 else -1)
    if not 0 <= other < len(ids):
        return
    ids[index], ids[other] = ids[other], ids[index]
    for position, sid in enumerate(ids):
        conn.execute("UPDATE order_stage SET position = ? WHERE id = ?", (position, sid))
    conn.commit()


REMOVABLE_SYSTEM = ("talk",)                    # «Переговоры» (the owner, 2026-10-19: not needed): the only system stage that may go, and only empty


def delete_stage(conn, stage_id) -> None:
    stage = get_stage(conn, stage_id)
    if stage["code"] and stage["code"] not in REMOVABLE_SYSTEM:
        raise OrderError("Системный этап удалить нельзя: его можно переименовать и перекрасить.")
    if conn.execute("SELECT COUNT(*) FROM order_card WHERE stage_id = ?", (stage_id,)).fetchone()[0]:
        raise OrderError("В этапе есть заказы: сначала перенесите их в другой этап.")
    if (conn.execute("SELECT COUNT(*) FROM order_rule WHERE action = 'move' AND arg = ? AND stage_id != ?", (str(stage_id), stage_id)).fetchone()[0]
            or conn.execute("SELECT COUNT(*) FROM order_command WHERE to_stage_id = ? AND stage_id != ?", (stage_id, stage_id)).fetchone()[0]):
        raise OrderError("На этот этап ссылаются правила или команды других этапов: сначала уберите их.")
    conn.execute("DELETE FROM order_rule WHERE stage_id = ?", (stage_id,))
    conn.execute("DELETE FROM order_command WHERE stage_id = ?", (stage_id,))
    conn.execute("DELETE FROM order_stage WHERE id = ?", (stage_id,))
    for position, sid in enumerate(s["id"] for s in list_stages(conn, stage["pipeline_id"])):
        conn.execute("UPDATE order_stage SET position = ? WHERE id = ?", (position, sid))
    conn.commit()


from . import order_points as points_store   # noqa: E402  (kept next to its first use)

CHAT_REF = re.compile(r"^Ч-(\d{1,9})$")
AVITO_PAGE = re.compile(r"^https://(www\.|m\.)?avito\.ru/[^\s<>\"']*$")


def chat_link(value):
    """(address, is_external) for the card's chat field when it holds our chat number or an Avito page; otherwise None."""
    text = str(value or "").strip()
    found = CHAT_REF.match(text)
    if found:
        return "/chats/%s" % found.group(1), False
    return (text, True) if AVITO_PAGE.match(text) else None


RETURN_KINDS = {"client": "клиент вернул нам", "supplier": "возврат поставщику"}
SOURCES = {"avito": "Авито", "repeat": "Повторное обращение", "pvz": "Передал ПВЗ", "shop": "Каталог клиента", "site": "Сайт", "bot": "Бот"}     # shop: the client's cart (shop_cart)
DEAL_KINDS = {"webmim": "Через WebMIM (перемещение)", "stock": "Из наличия точки"}
POINT_GOODS = "point"            # the code of a tyre of the point's stock the unload has not (a deal «stock» only); its purchase 0 = not given yet
MARKS = {"settled_point_at": "Расчёт с точкой", "codes_written_off_at": "Списание кодов маркировки", "settled_supplier_at": "Расчёты с поставщиком"}
EDITABLE = ("client_name", "client_phone", "avito_chat", "point_id", "delivery_date", "delivery_time", "tags", "comment",
            "webmim_id", "webmim_number", "webmim_status", "cancel_reason", "return_kind", "return_reason", "return_amount",
            "source", "deal_kind", "transfer_number", "settled_point_at", "codes_written_off_at", "settled_supplier_at", "responsible", "reserve_until",
            "special_terms", "special_amount", "prepay", "prepay_amount", "receipt_needed", "wait_wish", "wait_analogs", "wait_other_sizes")
LABELS = {"client_name": "Клиент", "client_phone": "Телефон", "avito_chat": "Чат Авито", "point_id": "Точка", "delivery_date": "Дата доставки",
          "delivery_time": "Время доставки", "tags": "Теги", "comment": "Комментарий", "webmim_id": "ID заказа WebMIM",
          "webmim_number": "Номер заказа WebMIM", "webmim_status": "Статус WebMIM", "cancel_reason": "Причина отмены",
          "return_kind": "Тип возврата", "return_reason": "Причина возврата", "return_amount": "Сумма возврата",
          "source": "Откуда", "deal_kind": "Тип сделки", "transfer_number": "Номер перемещения", "responsible": "Ответственный", "reserve_until": "Крайняя дата резерва", "special_terms": "Особые условия", "special_amount": "Сумма по особым условиям", "prepay": "Предоплата", "prepay_amount": "Сумма предоплаты",
          "receipt_needed": "Нужен товарный чек", "wait_wish": "Пожелания клиента (лист ожидания)", "wait_analogs": "Можно другие бренды", "wait_other_sizes": "Можно другие размеры", **MARKS}
CARD_FIELDS = ("id, pipeline_id, stage_id, client_name, client_phone, avito_chat, point_id, delivery_date, delivery_time, tags, comment, "
               "webmim_id, webmim_number, webmim_status, cancel_reason, return_kind, return_reason, return_amount, sale_ids, "
               "source, deal_kind, transfer_number, settled_point_at, codes_written_off_at, settled_supplier_at, responsible, reserve_until, special_terms, special_amount, prepay, prepay_amount, receipt_needed, "
               "wait_wish, wait_analogs, wait_other_sizes, created_at, created_by, entered_at, updated_at")
MAX_TAGS, MAX_TAG, MAX_COMMENT, MAX_NOTE = 10, 30, 2000, 2000
MAX_WISH = 1000                  # «Пожелания клиента» of «Лист ожидания» (the owner 2026-11-26): what the client waits for, in words


def tag_list(text) -> List[str]:
    seen: List[str] = []
    for part in str(text or "").split(","):
        tag = " ".join(part.split())
        if tag and tag not in seen:
            seen.append(tag)
    return seen


def _single(value, limit: int, label: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise OrderError("%s: не длиннее %d знаков." % (label, limit))
    return text


PREPAY_NEEDS_SUM = "Отмечена «Предоплата»: укажите сумму предоплаты в рублях (или снимите галочку)."


def needs_prepay_sum(prepay, amount) -> bool:
    """«Предоплата» ticked without its sum (the owner 2026-11-28: the sum is required)."""
    return bool(prepay) and not float(amount or 0) > 0


def _check_prepay(prepay, amount) -> None:
    if needs_prepay_sum(prepay, amount):
        raise OrderError(PREPAY_NEEDS_SUM)


def _clean(key: str, value, conn):
    label = LABELS[key]
    if key == "client_name":
        return _single(value, 120, label)
    if key == "client_phone":
        text = _single(value, 30, label)
        if text and not 10 <= len(re.sub(r"\D", "", text)) <= 15:
            raise OrderError("Телефон клиента: от 10 до 15 цифр.")
        return text                                                     # as typed: the texts to clients quote it; the client keeps it in E.164
    if key == "avito_chat":
        return _single(value, 200, label)
    if key == "point_id":
        text = str(value or "").strip()
        if not text:
            return None
        if not (text.isascii() and text.isdigit()):
            raise OrderError("Точка выбрана неверно.")
        try:
            points_store.get_point(conn, int(text))
        except points_store.PointError:
            raise OrderError("Такой точки нет.")
        return int(text)
    if key in ("delivery_date", "reserve_until"):
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            raise OrderError("%s: формат ГГГГ-ММ-ДД." % label)
        if not date(2020, 1, 1) <= parsed <= date(2100, 1, 1) or len(text) != 10:
            raise OrderError("%s вне разумных пределов." % label)
        return parsed.isoformat()
    if key == "delivery_time":
        return _single(value, 60, label)
    if key == "tags":
        tags = tag_list(value)
        if len(tags) > MAX_TAGS or any(len(t) > MAX_TAG for t in tags):
            raise OrderError("Теги: не больше %d, каждый не длиннее %d знаков." % (MAX_TAGS, MAX_TAG))
        return ",".join(tags)
    if key == "comment":
        text = str(value or "").strip()
        if len(text) > MAX_COMMENT:
            raise OrderError("Комментарий не длиннее %d знаков." % MAX_COMMENT)
        return text
    if key == "source":
        text = str(value or "")
        if text and text not in SOURCES:
            raise OrderError("Откуда: Авито, повторное обращение, передал ПВЗ, каталог клиента или сайт.")
        return text
    if key == "deal_kind":
        text = str(value or "webmim")
        if text not in DEAL_KINDS:
            raise OrderError("Тип сделки: через WebMIM или из наличия точки.")
        return text
    if key == "transfer_number":
        return _single(value, 40, label)
    if key == "special_terms":
        return _single(value, 300, label)
    if key in ("special_amount", "prepay_amount"):
        if not str(value or "").strip():
            return 0.0
        try:
            amount = parse_amount(value)                                       # the project's way: «1.500» is 1500, «5 000 ₽» is 5000
        except ValueError:
            raise OrderError("%s: число." % label)
        if not 0 <= amount <= 10_000_000 or amount != amount:
            raise OrderError("%s: от 0 до 10 000 000 ₽." % label)
        return round(amount, 2)
    if key == "wait_wish":
        text = str(value or "").strip()
        if len(text) > MAX_WISH:
            raise OrderError("Пожелания клиента: не длиннее %d знаков." % MAX_WISH)
        return text
    if key in ("receipt_needed", "prepay", "wait_analogs", "wait_other_sizes"):
        return 1 if str(value or "").strip().lower() in ("1", "on", "true", "да") else 0
    if key == "responsible":
        return _single(value, 60, label)
    if key in MARKS:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            parsed = date.fromisoformat(text)
        except ValueError:
            raise OrderError("%s: дата в формате ГГГГ-ММ-ДД." % label)
        if not date(2020, 1, 1) <= parsed <= date(2100, 1, 1) or len(text) != 10:
            raise OrderError("%s: дата вне разумных пределов." % label)
        return parsed.isoformat()
    if key in ("webmim_id", "webmim_number", "webmim_status"):
        return _single(value, 60, label)
    if key in ("cancel_reason", "return_reason"):
        return _single(value, 300, label)
    if key == "return_kind":
        text = str(value or "")
        if text and text not in RETURN_KINDS:
            raise OrderError("Тип возврата: клиент вернул нам или возврат поставщику.")
        return text
    if key == "return_amount":
        raw = re.sub(r"[\s ₽]", "", str(value or "0")).replace(",", ".")
        try:
            amount = float(raw)
        except ValueError:
            raise OrderError("Сумма возврата: число.")
        if not 0 <= amount <= 10_000_000 or amount != amount:
            raise OrderError("Сумма возврата: от 0 до 10 000 000 ₽.")
        return round(amount, 2)
    raise OrderError("Неизвестное поле.")


def add_event(conn, card_id, now: str, author: str, kind: str, text: str, level: str = "") -> None:
    """A record of the order journal; its colour (order_alerts) is given or follows from the kind and the text."""
    from . import store
    author = store.actor(author)                              # «Работать как …»: never the client's nor the driver's own login
    level = order_alerts.check_level(level) if level else order_alerts.level_for(kind, text)
    event_id = conn.execute("INSERT INTO order_event (order_id, at, author, kind, text, level) VALUES (?,?,?,?,?,?)",
                            (card_id, now, author, kind, text, level)).lastrowid
    if level in ("red", "yellow") or kind in ("handoff", "stage"):                 # an alert that needs a person: its task of «Задачи» (2026-12-04)
        from . import alert_tasks
        alert_tasks.on_event(conn, card_id, event_id, now, author, kind, text, level)


def list_events(conn, card_id) -> List[dict]:
    events = [{"id": r[0], "at": r[1], "author": r[2], "kind": r[3], "text": r[4], "level": r[5]} for r in conn.execute(
        "SELECT id, at, author, kind, text, level FROM order_event WHERE order_id = ? ORDER BY id DESC", (card_id,))]
    for event in events:
        event["level"] = order_alerts.level_of(event)
    return events


def _first_stage(conn, pipeline_id: int = DEFAULT_PIPELINE) -> dict:
    stages = list_stages(conn, pipeline_id)
    for stage in stages:
        if stage["code"] == "new":
            return stage
    if not stages:
        raise OrderError("Воронка не настроена.")
    return stages[0]


def create_card(conn, fields: dict, now: str, author: str, require_contact: bool = True, commit: bool = True, stage: Optional[dict] = None,
                scope_point: Optional[int] = None, many_open: bool = False) -> int:
    """A new card on the first stage (or on `stage`). `commit=False` writes it without saving and without the rules of the stage: the caller saves and fires them.
    Refused (OpenOrderExists) while the client's phone has an open order of the same point or of no point (open_order_conflict);
    `scope_point`: the point the order is made for when the caller sets it after (a call, a chat of a point's account).
    `many_open`: the rule does not hold (an order of the client's catalog: a buyer makes several, the owner 2026-10-30)."""
    clean = {k: _clean(k, v, conn) for k, v in fields.items() if k in EDITABLE}
    _check_prepay(clean.get("prepay", 0), clean.get("prepay_amount", 0.0))
    if require_contact and not any(clean.get(k) for k in ("client_name", "client_phone", "avito_chat")):
        raise OrderError("Укажите хотя бы имя, телефон или чат клиента.")
    stage = stage or _first_stage(conn)
    base = {"client_name": "", "client_phone": "", "avito_chat": "", "point_id": None, "delivery_date": "", "delivery_time": "", "tags": "",
            "comment": "", "webmim_id": "", "webmim_number": "", "webmim_status": "", "cancel_reason": "", "return_kind": "",
            "return_reason": "", "return_amount": 0.0, "responsible": ""}
    base.update(clean)
    keys = sorted(base)
    cur = conn.execute(
        "INSERT INTO order_card (stage_id, %s, created_at, created_by, entered_at, updated_at) VALUES (?, %s, ?, ?, ?, ?)" % (
            ", ".join(keys), ", ".join("?" for _ in keys)),
        [stage["id"]] + [base[k] for k in keys] + [now, author, now, now])
    busy = None if many_open else open_order_conflict(conn, base["client_phone"], base["point_id"] or scope_point, besides=cur.lastrowid)
    if busy is not None:                                      # asked after the insert: the write holds the lock, so two tabs at once make one order
        if commit:
            conn.rollback()                                   # the caller saves nothing of it; with commit=False the caller rolls back
        raise OpenOrderExists(busy["id"])
    if base["webmim_number"]:                                 # typed in the window of a new order: after the release too (re-review 2026-11-09)
        _mark_number(conn, cur.lastrowid, base["webmim_number"], now)
    add_event(conn, cur.lastrowid, now, author, "created", "Заказ создан на этапе «%s»" % stage["name"])
    if stage.get("code") == "at_point":                       # made right on «На точке» (a merge): the tyres are there
        from . import point_arrival
        point_arrival.came(conn, cur.lastrowid, now, author)
    _attach_client(conn, cur.lastrowid, now, author)
    if commit:
        conn.commit()
        _fire_rules(conn, cur.lastrowid, now, ())
    return cur.lastrowid


def create_card_with_items(conn, fields: dict, items: List[dict], now: str, author: str, require_contact: bool = True,
                           scope_point: Optional[int] = None, stage: Optional[dict] = None, events: tuple = ()) -> int:
    """A new card with its positions, all or nothing: a position that cannot be added leaves no card behind. `items` are the keyword
    arguments of add_item (with qty). The rules of the first stage run after the positions, so that their texts see them.
    `stage`: the card is made right on it (the window's «Поставить в ожидание»: «Ожидает наличие»); `events`: (kind, text) for its journal."""
    try:
        card_id = create_card(conn, fields, now, author, require_contact, commit=False, scope_point=scope_point, stage=stage)
        for item in items:
            add_item(conn, card_id, now=now, author=author, commit=False, **item)
        for kind, text in events:
            add_event(conn, card_id, now, author, kind, text)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    _fire_rules(conn, card_id, now, ())
    return card_id


def _row(conn, card_id) -> dict:
    row = conn.execute("SELECT %s FROM order_card WHERE id = ?" % CARD_FIELDS, (card_id,)).fetchone()
    if row is None:
        raise OrderError("Такого заказа нет.")
    return dict(zip([c.strip() for c in CARD_FIELDS.split(",")], row))


def get_card(conn, card_id) -> dict:
    card = _row(conn, card_id)
    card["stage"] = get_stage(conn, card["stage_id"])
    row = conn.execute("SELECT c.id, c.name FROM client_order l JOIN client c ON c.id = l.client_id WHERE l.order_id = ?", (card_id,)).fetchone()
    card["client"] = {"id": row[0], "name": row[1]} if row else None
    try:
        card["point"] = points_store.get_point(conn, card["point_id"]) if card["point_id"] else None
    except points_store.PointError:
        card["point"] = None
    card["tags"] = tag_list(card["tags"])
    card["sale_ids"] = json.loads(card["sale_ids"] or "[]")
    card["items"] = list_items(conn, card_id)
    from . import order_wait
    card["wants"] = order_wait.list_wants(conn, card_id)
    made_by = "" if acting(card["created_by"]) else card["created_by"]    # «<name> за точку «X»» is no login: the point's rules
    card["responsible"] = card["responsible"] or made_by                         # whoever made the card answers for it until another manager is named
    from . import oth_sale
    card["in_stock"] = int(card_id) in oth_sale.in_stock_ids(conn, [card_id])   # every tyre taken from «На ОТХ»: no date of delivery (2026-10-30)
    from . import order_intercity
    card["intercity"] = order_intercity.of(conn, card_id)                       # «Доставка в другой город» (2026-11-02)
    from . import oth_storage
    card["oth_record"] = oth_storage.is_record(conn, card_id)                   # a record of storage: tyres at the point, no client (2026-11-10)
    return card


def card_view(card: dict, conn=None) -> dict:
    """The head of the order's card in the one look of the cards (_entity.html), a dict ready to be JSON; with `conn` the day of the stage
    is the real one (stage_since)."""
    stage = card["stage"]
    tone = {"won": "ok", "open": "neutral", "closed": "warn"}.get(stage["kind"], "err")
    name = card["client_name"] or "Клиент без имени"
    return {"type": "order", "kind": "Заказ", "ref": "№%d" % card["id"], "title": name, "hint": "Заказ №%d · %s" % (card["id"], name),
            "status": {"text": stage["name"], "tone": tone, "since": stage_day(stage_since(conn, card) if conn is not None else card["entered_at"])},
            "crumbs": [{"label": "Заказы", "href": "/orders"}, {"label": "№%d" % card["id"]}]}


def _placed_stage(conn, stage: Optional[dict] = None) -> Optional[dict]:
    """«Заказ оформлен» of the funnel of `stage` («Воронка 1» without it): an own stage after it needs the data of placing."""
    return role_stage(conn, "placed", pipeline_id=(stage or {}).get("pipeline_id"))


def gaps_to_place(conn, card: dict) -> List[str]:
    """What the card lacks for «Заказ оформлен» and every stage after it (the same check the move makes)."""
    placed = _placed_stage(conn, card["stage"])
    return missing_for(card, placed, placed) if placed else []


def _stage_gaps(conn, card_id) -> List[str]:
    """What the card's CURRENT stage needs and the card lacks."""
    card = get_card(conn, card_id)
    return missing_for(card, card["stage"], _placed_stage(conn, card["stage"]))


def _guard_stage(conn, card_id, before: List[str]) -> None:
    """A change must not take away what the card's stage needs (later steps send it to the supplier and the point)."""
    new = [gap for gap in _stage_gaps(conn, card_id) if gap not in before]
    if new:
        stage = get_card(conn, card_id)["stage"]["name"]
        raise OrderError("Заказ на этапе «%s»: нельзя убрать — %s. Верните его на более ранний этап, чтобы править." % (stage, ", ".join(new)))


NUMBER_AT = "webmim_number_at:%d"     # app_state: {"number", "at"} of the WebMIM number's last save (none: typed before 2026-11-09's release)


def _mark_number(conn, card_id, number, now: str) -> None:
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (NUMBER_AT % int(card_id), json.dumps({"number": number, "at": now}, ensure_ascii=False)))


def update_card(conn, card_id, changes: dict, now: str, author: str, commit: bool = True, link_client: Optional[bool] = None) -> List[str]:
    """Save the fields. A new phone joins the order to its client (`link_client`), except on «На ОТХ»: the client refused, the order is
    not theirs (хвост З15: no empty client is made, no phone is added to the client put aside)."""
    card = _row(conn, card_id)
    clean = {k: _clean(k, v, conn) for k, v in changes.items() if k in EDITABLE}
    _check_prepay(clean.get("prepay", card["prepay"]), clean.get("prepay_amount", card["prepay_amount"]))
    changed = {k: v for k, v in clean.items() if card[k] != v and not (k in ("return_amount", "special_amount", "prepay_amount") and float(card[k]) == float(v))}
    if not changed:
        return []
    before = _stage_gaps(conn, card_id)
    conn.execute("UPDATE order_card SET %s, updated_at = ? WHERE id = ?" % ", ".join("%s = ?" % k for k in changed),
                 list(changed.values()) + [now, card_id])
    if "webmim_number" in changed:                                      # when it was typed (webmim_cabinet.typed_since_release)
        _mark_number(conn, card_id, changed["webmim_number"], now)
    for key, value in changed.items():
        if key in ("receipt_needed", "prepay", "wait_analogs", "wait_other_sizes"):
            shown = "да" if value else "нет"
        elif key in ("special_amount", "prepay_amount"):
            shown = ("%.2f" % value).rstrip("0").rstrip(".") if value else "(пусто)"
        else:
            shown = "(пусто)" if value in ("", None, 0, 0.0) else str(value)[:80]
        add_event(conn, card_id, now, author, "field", "%s: %s" % (LABELS[key], shown))
    if changed.get("wait_analogs") == 1 or changed.get("wait_other_sizes") == 1:
        analogs_to_wants(conn, card_id, now, author, brands=changed.get("wait_analogs") == 1, sizes=changed.get("wait_other_sizes") == 1)
    try:
        _guard_stage(conn, card_id, before)
    except OrderError:
        conn.rollback()
        raise
    if link_client is None:
        link_client = (conn.execute("SELECT code FROM order_stage WHERE id = ?", (card["stage_id"],)).fetchone() or [""])[0] not in RETURN_STAGES
    if "client_phone" in changed and link_client:
        _attach_client(conn, card_id, now, author)
    from . import oth_sale
    oth_sale.numbers_written(conn, card_id, changed, now, author)
    if commit:
        conn.commit()
    return list(changed)


def analogs_to_wants(conn, card_id, now: str, author: str, brands: bool = True, sizes: bool = False) -> int:
    """«Можно другие бренды» / «Можно другие размеры» of the order ticked (the owner 2026-11-26, two ticks): every line of «Что нужно
    клиенту» gets the same tick; saved with the caller's change. Unticked, the lines stay as they are (a tick set by hand is the manager's).
    Returns the lines changed."""
    changed = 0
    for wanted, column, words in ((brands, "any_brand", "можно другие бренды"), (sizes, "any_size", "можно другие размеры")):
        if not wanted:
            continue
        cur = conn.execute("UPDATE order_want SET %s = 1 WHERE order_id = ? AND %s = 0" % (column, column), (card_id,))
        if cur.rowcount:
            add_event(conn, card_id, now, author, "want", "В строках «Что нужно клиенту» отмечено «%s» (%d)" % (words, cur.rowcount))
        changed += cur.rowcount
    return changed


def _attach_client(conn, card_id, now: str, author: str) -> None:
    """The order joins the client of its phone (clients.attach_order); saved with the order's own change. Never breaks the order."""
    from . import clients
    conn.execute("SAVEPOINT client_link")                               # a half-made client is undone, the order is kept
    try:
        clients.attach_order(conn, card_id, now, author)
        conn.execute("RELEASE client_link")
    except sqlite3.Error:
        conn.execute("ROLLBACK TO client_link")
        conn.execute("RELEASE client_link")
        logging.getLogger("tires_sync.orders").exception("the client of order %s could not be found", card_id)


def add_note(conn, card_id, text, now: str, author: str) -> None:
    _row(conn, card_id)
    text = str(text or "").strip()
    if not text or len(text) > MAX_NOTE:
        raise OrderError("Заметка: от 1 до %d знаков." % MAX_NOTE)
    add_event(conn, card_id, now, author, "note", text)
    conn.commit()


ITEM_FIELDS = ("id, order_id, goods_id, code, name, brand_key, season, diameter, territory, qty, supplier_price, sale_unit, terms, fee_pct, promo_pct, "
               "purchase_manual, sale_mark")


def _number(value, label: str, low: float, high: float, low_open: bool = False) -> float:
    try:
        number = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else parse_amount(value)
    except (TypeError, ValueError):
        raise OrderError("%s: нужно число." % label)
    if number != number or number in (float("inf"), float("-inf")) or number > high or number < low or (low_open and number == low):
        raise OrderError("%s вне допустимых пределов." % label)
    return number


def _qty(value) -> int:
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise OrderError("Количество: целое число от 1 до 100.")
    try:
        qty = int(value) if isinstance(value, (int, float)) else int(str(value).strip())
    except (TypeError, ValueError):
        raise OrderError("Количество: целое число от 1 до 100.")
    if not 1 <= qty <= 100:
        raise OrderError("Количество: целое число от 1 до 100.")
    return qty


def item_money(item: dict, pricing: Optional[dict] = None, day: Optional[str] = None) -> dict:
    """The money of a position: its kept terms counted by the one rule (calc_terms.counted with `pricing`: a discount brand adds only
    ЁЖ, the owner 2026-12-03) — the same the sale of it writes (sales.add_sale). The kept terms themselves stay as they are. `day`: the
    day of the order (the brand's % in force then, the owner 2026-12-04)."""
    terms = calc_terms.counted(item["terms"] or None, pricing, item.get("brand_key") or "", item.get("season") or "", item.get("diameter"),
                               day)
    from .supplier_sale import is_hand, is_marked, purchase_of    # a supplier's sale: its price is the purchase (the owner 2026-12-10)
    price, clearance = purchase_of(pricing, item.get("goods_id"), day, float(item["supplier_price"]), is_hand(item), is_marked(item))
    return economics.unit(price, float(item["sale_unit"]), terms or None, float(item["fee_pct"]),
                          float(item["promo_pct"]), int(item["qty"]), clearance=clearance)


def _item(row, pricing: Optional[dict] = None, days: Optional[Dict[int, str]] = None) -> dict:
    item = dict(zip([c.strip() for c in ITEM_FIELDS.split(",")], row))
    item["terms"] = json.loads(item["terms"] or "{}")
    item["money"] = item_money(item, pricing, (days or {}).get(item["order_id"]))
    return item


def _order_days(conn, ids) -> Dict[int, str]:
    """The day of each order the terms are taken on (calc_terms.order_day: the WebMIM invoice, else the day it was made): the brand's %
    of «Бренды и наценки» in force then counts its positions (the owner 2026-12-04)."""
    out = {}
    ids = sorted({int(i) for i in ids})
    for at in range(0, len(ids), 500):
        part = ids[at:at + 500]
        for r in conn.execute("SELECT id, created_at, webmim_id, webmim_number FROM order_card WHERE id IN (%s)" % ",".join("?" * len(part)), part):
            out[r[0]] = calc_terms.order_day(conn, {"id": r[0], "created_at": r[1], "webmim_id": r[2], "webmim_number": r[3]})
    return out


def list_items(conn, card_id) -> List[dict]:
    pricing = calc_terms.pricing_of(conn)
    days = _order_days(conn, [card_id]) if card_id is not None and (getattr(pricing, "has_changes", False) or getattr(pricing, "sales", None)
                                                                  or getattr(pricing, calc_terms.GENERAL_ATTR, None)) else {}
    return [_item(row, pricing, days) for row in conn.execute("SELECT %s FROM order_item WHERE order_id = ? ORDER BY id" % ITEM_FIELDS, (card_id,))]


def items_of(conn, card_ids) -> Dict[int, List[dict]]:
    """The positions of many orders, as list_items gives them, in one query per 500 orders (a list of cards, not a query per card).
    An order with no positions has no key."""
    ids, out = sorted({int(i) for i in card_ids}), {}
    pricing = calc_terms.pricing_of(conn) if ids else {}
    days = _order_days(conn, ids) if ids and (getattr(pricing, "has_changes", False) or getattr(pricing, "sales", None)
                                                                  or getattr(pricing, calc_terms.GENERAL_ATTR, None)) else {}
    for at in range(0, len(ids), 500):
        part = ids[at:at + 500]
        for row in conn.execute("SELECT %s FROM order_item WHERE order_id IN (%s) ORDER BY id" % (ITEM_FIELDS, ",".join("?" * len(part))), part):
            item = _item(row, pricing, days)
            out.setdefault(item["order_id"], []).append(item)
    return out


def totals(items: List[dict]) -> dict:
    """The money of the order's positions. A position with the purchase 0 (a point tyre before its purchase is typed) makes the margin
    unknown (None, the names in `no_purchase`): never a made-up profit (record_sales refuses it the same way)."""
    unknown = [i["name"] for i in items if not float(i["supplier_price"]) > 0]
    return {"sale": round(sum(i["money"]["sale"] for i in items), 2), "cost": round(sum(i["money"]["cost"] for i in items), 2),
            "margin": None if unknown else round(sum(i["money"]["margin"] for i in items), 2), "no_purchase": unknown,
            "qty": sum(int(i["qty"]) for i in items)}


def _no_sale(conn, card_id) -> None:
    """The positions of an order with a recorded sale are frozen: the order and «Продажи» must show the same money."""
    if json.loads(_row(conn, card_id)["sale_ids"] or "[]"):
        raise OrderError("По заказу записана продажа: сначала сторнируйте её, потом правьте позиции.")


def add_item(conn, card_id, *, goods_id, name, brand_key, season, diameter, territory, qty, sale_unit, supplier_price, terms,
             fee_pct, promo_pct, now: str, author: str, code: str = "", commit: bool = True, awaiting_sale_price: bool = False) -> int:
    _row(conn, card_id)
    _no_sale(conn, card_id)
    goods_id, name = str(goods_id or "").strip(), " ".join(str(name or "").split())
    if not goods_id or not name or len(name) > 200:
        raise OrderError("Позиция не указана.")
    point = goods_id == POINT_GOODS
    if point and _row(conn, card_id)["deal_kind"] != "stock":
        raise OrderError("Шину без выгрузки WebMIM можно добавить только в сделку «Из наличия точки»: выберите этот тип сделки и нажмите «Сохранить».")
    qty = _qty(qty)
    sale = 0 if awaiting_sale_price else _number(sale_unit, "Цена продажи", 0, 1_000_000, low_open=True)
    price = _number(supplier_price, "Цена поставщика", 0, 10_000_000, low_open=not point)       # a point tyre: 0 until the purchase is typed
    fee = _number(fee_pct or 0, "Комиссия", 0, 100)
    promo = _number(promo_pct or 0, "Реклама", 0, 100)
    cur = conn.execute(
        "INSERT INTO order_item (order_id, goods_id, code, name, brand_key, season, diameter, territory, qty, supplier_price, sale_unit, terms, fee_pct, promo_pct,"
        " purchase_manual) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (card_id, goods_id, str(code or "").strip()[:60], name, str(brand_key or ""), str(season or "all"), int(diameter or 0), str(territory or ""), qty, price, sale,
         json.dumps(terms or {}, ensure_ascii=False), fee, promo, 1 if point else 0))
    price_note = " · цена продажи не указана" if awaiting_sale_price else " по %s ₽" % format(sale, ".0f")
    add_event(conn, card_id, now, author, "item", "Добавлено: %s × %d%s" % (name, qty, price_note))
    order_alerts.resolve_position_added(conn, card_id, now, author)          # «Позиция не добавлена» of before is fixed
    from . import oth_sale
    oth_sale.items_changed(conn, card_id, now, author)                  # a number of tyres «с ОТХ» gives way: the supplier is to be asked
    if commit:
        conn.commit()
    return cur.lastrowid


def _item_row(conn, item_id) -> dict:
    row = conn.execute("SELECT order_id, name, qty, sale_unit, supplier_price FROM order_item WHERE id = ?", (item_id,)).fetchone()
    if row is None:
        raise OrderError("Такой позиции нет.")
    return {"order_id": row[0], "name": row[1], "qty": row[2], "sale_unit": row[3], "supplier_price": row[4]}


def _purchase_audit(conn, now: str, author: str, card_id, item_id, before: float, after: float, source: str, mark=None) -> None:
    """The purchase is money: the journal of the order names no amount (everybody reads it), the audit keeps «было → стало». `mark`: the
    purchase_manual before a hand change (1 — kept from another order, «с ОТХ» or merged: «Вернуть автоматическую» puts it back)."""
    detail = {"order": card_id, "item": item_id, "from": before, "to": after, "source": source}
    if mark is not None:
        detail["mark"] = int(mark)
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_item_purchase", json.dumps(detail)))


def update_item(conn, item_id, qty, sale_unit, now: str, author: str, supplier_price=None) -> None:
    """supplier_price: the purchase typed by hand (only with the money right; None keeps it). A changed one is marked «вручную»: WebMIM then keeps off it."""
    old = _item_row(conn, item_id)
    _no_sale(conn, old["order_id"])
    qty = _qty(qty)
    if qty != int(old["qty"]) and _from_oth(conn, item_id):
        raise OrderError("Это шины с ОТХ: их количество не меняется. Нажмите «Вернуть на ОТХ» и возьмите снова сколько нужно.")
    sale = _number(sale_unit, "Цена продажи", 0, 1_000_000, low_open=True)
    price = None if supplier_price is None else _number(supplier_price, "Закупка за 1 шт", 0, 10_000_000, low_open=True)
    conn.execute("UPDATE order_item SET qty = ?, sale_unit = ? WHERE id = ?", (qty, sale, item_id))
    try:
        _no_sale(conn, old["order_id"])          # again under the write lock: a sale recorded a moment ago keeps its money (2026-12-14)
    except OrderError:
        conn.rollback()
        raise
    add_event(conn, old["order_id"], now, author, "item", "Изменено: %s × %d по %s ₽" % (old["name"], qty, format(sale, ".0f")))
    if price is not None and round(price, 2) != round(float(old["supplier_price"]), 2):     # the field shows kopecks: an untouched one is no change
        mark_was = int(_money_item(conn, item_id)["purchase_manual"] or 0)
        conn.execute("UPDATE order_item SET purchase_auto = CASE WHEN purchase_manual = 0 THEN supplier_price ELSE purchase_auto END, "
                     "supplier_price = ?, purchase_manual = ? WHERE id = ?", (price, HAND, item_id))
        add_event(conn, old["order_id"], now, author, "item", "Закупка изменена вручную: %s" % old["name"])
        _purchase_audit(conn, now, author, old["order_id"], item_id, float(old["supplier_price"]), price, "manual", mark_was)
    conn.commit()


HAND = 2                          # order_item.purchase_manual: typed by a person in the card (supplier_sale.HAND); 1 — kept from another order


def _is_hand(item) -> bool:
    from .supplier_sale import is_hand
    return is_hand(item)


def _money_item(conn, item_id) -> dict:
    row = conn.execute("SELECT order_id, name, qty, supplier_price, purchase_manual, purchase_auto, goods_id FROM order_item WHERE id = ?",
                       (item_id,)).fetchone()
    if row is None:
        raise OrderError("Такой позиции нет.")
    return dict(zip(("order_id", "name", "qty", "supplier_price", "purchase_manual", "purchase_auto", "goods_id"), row))


def _lock_item(conn, item_id) -> None:
    """The write lock before the purchase of a position is read and changed (a no-op write): «Записать продажу» claims the order under the
    same lock, so the sale and the purchase never cross — a sale written a moment ago is seen and counted again, a change made a moment
    ago is what the sale reads (record_sales reads its positions after its claim). The caller commits or rolls back."""
    if conn.execute("UPDATE order_item SET id = id WHERE id = ?", (item_id,)).rowcount != 1:
        conn.rollback()
        raise OrderError("Такой позиции нет.")


def _rub(value: float) -> str:
    text = "{:,.2f}".format(float(value)).replace(",", "\u00a0").replace(".", ",")
    return (text[:-3] if text.endswith(",00") else text) + "\u00a0₽"


def _purchase_sale_line(conn, card: dict, item_id: int, today: str):
    """The sale line of this position when the order's sale is recorded: (sale row, card) or None (no sale). Refused (OrderError) while the
    sale is being written, when its line cannot be found or lies in a closed period (#168: a closed period never changes)."""
    if not card["sale_ids"]:
        return None
    if -1 in card["sale_ids"]:
        raise OrderError("Продажа по заказу сейчас записывается: обновите страницу через минуту.")
    sold = [it for it in card["items"] if int(it["qty"]) >= 1]
    ids = [i for i in card["sale_ids"] if i > 0]
    pairs = dict(zip([it["id"] for it in sold], ids)) if len(sold) == len(ids) else {}
    sale_id = pairs.get(item_id)
    row = conn.execute("SELECT id, day, goods_id, pieces, sale_total, reversed_at FROM sale WHERE id = ?", (sale_id,)).fetchone() if sale_id else None
    item = next((it for it in sold if it["id"] == item_id), None)
    if row is None or row[5] is not None or item is None or str(row[2]) != str(item["goods_id"]) or int(row[3]) != int(item["qty"]):
        raise OrderError("Не нашли строку продажи этой позиции: сторнируйте продажу заказа, поправьте закупку и запишите продажу снова.")
    closed = sales_store._closed_text(conn, row[1], "правка закупки проданного заказа", today,
                                      "Продажа остаётся в закрытом периоде; разницу оформите корректировкой следующего периода "
                                      "(«Раздел прибыли» → «Корректировка»).")
    if closed:
        raise OrderError(closed)
    return {"id": row[0], "day": row[1], "pieces": int(row[3]), "sale_total": float(row[4]), "item": item}


def _reprice_sale(conn, card: dict, line: dict, price: float, hand: bool, marked: Optional[bool] = None) -> None:
    """The sale line of a sold order gets the money of the new purchase, by the very count sales.add_sale wrote it with (the order's day,
    its kept terms, the commission and the promotion of the position); its id, day, revenue, point and order stay (terms_recount does the
    same). The ДДС rows of the sales are made again (finance_dds.refresh). No commit."""
    item = line["item"]
    pricing = calc_terms.pricing_of(conn)
    terms_day = calc_terms.order_day(conn, card)
    terms = calc_terms.counted(item["terms"] or None, pricing, item["brand_key"] or "-", item["season"], item["diameter"], terms_day)
    from .supplier_sale import is_marked, purchase_of
    marked = is_marked(item) if marked is None else marked                # «Распродажа» by hand (set_sale_mark): no bonus
    buy, clearance = purchase_of(pricing, item["goods_id"], terms_day or line["day"], float(price), hand, marked)
    money = economics.unit(float(buy), line["sale_total"] / line["pieces"], terms, float(item["fee_pct"]), float(item["promo_pct"]),
                           line["pieces"], clearance=clearance)
    conn.execute("UPDATE sale SET price_total = ?, cost_total = ?, bonus_total = ?, monthly_total = ?, fee_total = ?, promo_total = ?, "
                 "margin_total = ? WHERE id = ? AND reversed_at IS NULL",
                 (money["price"], money["cost"], money["bonus"], money["monthly"], money["fee"], money["promo"], money["margin"], line["id"]))
    from . import finance_dds
    finance_dds.refresh(conn, "")


def set_purchase(conn, item_id, value, now: str, author: str, today: Optional[str] = None) -> dict:
    """«Закупка» of a position typed in the card (the owner 2026-12-12): it beats the supplier's price and its sale (purchase_manual = HAND),
    WebMIM keeps off it, the journal of the order says «было → стало» and who (an event of kind «purchase»: only for who sees the money),
    the audit too. A sold order: its sale line gets the new money (_reprice_sale), refused in a closed period. {"changed", "price"}."""
    _money_item(conn, item_id)
    price = _number(value, "Закупка за 1 шт", 0, 10_000_000, low_open=True)
    price = round(price, 2)
    _lock_item(conn, item_id)
    try:
        old = _money_item(conn, item_id)                 # read under the lock: a sale or another change of a moment ago is seen
        before = round(float(old["supplier_price"] or 0), 2)
        if price == before:                              # the field shows kopecks: an untouched one is no change
            conn.rollback()
            return {"changed": False, "price": price}
        card = get_card(conn, old["order_id"])
        line = _purchase_sale_line(conn, card, int(item_id), today or now[:10])
        conn.execute("UPDATE order_item SET purchase_auto = CASE WHEN purchase_manual = 0 THEN supplier_price ELSE purchase_auto END, "
                     "supplier_price = ?, purchase_manual = ? WHERE id = ?", (price, HAND, item_id))
        if line is not None:
            _reprice_sale(conn, card, line, price, True)
        add_event(conn, old["order_id"], now, author, "purchase", "Закупка «%s»: %s → %s за 1 шт (вручную)%s" % (
            old["name"], _rub(before) if before > 0 else "не указана", _rub(price), "; продажа пересчитана" if line is not None else ""))
        _purchase_audit(conn, now, author, old["order_id"], item_id, before, price, "manual", int(old["purchase_manual"] or 0))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"changed": True, "price": price}


def _hand_start(conn, item_id):
    """(price, mark) before the hand run the position is in: the last hand change made over a not-hand purchase (its «было» and the mark
    it had: 0 automatic, 1 kept from another order); the hand changes of before 2026-12-14 name no mark — then the first one, mark 0
    (a hand price of before 2026-12-12 goes back to automatic). None: nothing to go back to."""
    started, first = None, None
    for (detail,) in conn.execute("SELECT detail FROM audit WHERE action = 'order_item_purchase' AND detail LIKE ? ORDER BY id",
                                  ('%%"item": %d,%%' % int(item_id),)):
        try:
            got = json.loads(detail)
        except ValueError:
            continue
        if got.get("item") != int(item_id) or got.get("source") not in ("manual", "merge"):
            continue
        if first is None and float(got.get("from") or 0) > 0:
            first = (round(float(got["from"]), 2), 0)
        if got.get("mark") in (0, 1):
            started = (round(float(got.get("from") or 0), 2), int(got["mark"]))
    if started is not None:
        return started if started[0] > 0 else None
    return first


def auto_purchase(conn, item_id) -> Optional[float]:
    """The purchase a hand one replaced: kept when it was typed (purchase_auto), else the «было» of the hand run in the audit (_hand_start).
    None: no hand purchase or nothing to go back to."""
    old = _money_item(conn, item_id)
    if not int(old["purchase_manual"] or 0):
        return None
    if int(old["purchase_manual"]) == HAND and float(old["purchase_auto"] or 0) > 0:
        return round(float(old["purchase_auto"]), 2)
    start = _hand_start(conn, item_id)
    return start[0] if start else None


def _back_mark(conn, item, item_id) -> int:
    """The purchase_manual «Вернуть автоматическую» puts back: 0 when the hand price replaced an automatic one (purchase_auto kept), else
    the mark of the hand run's start — 1 for a position «с ОТХ» or merged: WebMIM keeps off it again."""
    if int(item["purchase_manual"] or 0) == HAND and float(item["purchase_auto"] or 0) > 0:
        return 0
    start = _hand_start(conn, item_id)
    return start[1] if start else 0


def reset_purchase(conn, item_id, now: str, author: str, today: Optional[str] = None) -> dict:
    """«Вернуть автоматическую»: the purchase the hand one replaced (auto_purchase), the mark «вручную» off — WebMIM and the supplier's
    sale count it again. Journal «было → стало», the audit; a sold order as set_purchase (closed period: refused). {"price"}."""
    _money_item(conn, item_id)
    _lock_item(conn, item_id)
    try:
        old = _money_item(conn, item_id)                 # read under the lock (see set_purchase)
        if not int(old["purchase_manual"] or 0):
            raise OrderError("Закупка этой позиции и так автоматическая.")
        auto = auto_purchase(conn, item_id)
        if auto is None:
            raise OrderError("Автоматической закупки для этой позиции нет: впишите закупку вручную.")
        before = round(float(old["supplier_price"] or 0), 2)
        card = get_card(conn, old["order_id"])
        line = _purchase_sale_line(conn, card, int(item_id), today or now[:10])
        mark = _back_mark(conn, old, item_id)
        conn.execute("UPDATE order_item SET supplier_price = ?, purchase_manual = ?, purchase_auto = 0 WHERE id = ?", (auto, mark, item_id))
        if line is not None:
            _reprice_sale(conn, card, line, auto, False)
        add_event(conn, old["order_id"], now, author, "purchase", "Закупка «%s»: %s → %s за 1 шт (вернули автоматическую)%s" % (
            old["name"], _rub(before), _rub(auto), "; продажа пересчитана" if line is not None else ""))
        _purchase_audit(conn, now, author, old["order_id"], item_id, before, auto, "auto_back")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"price": auto}


# «Распродажа» by hand (the owner 2026-12-25): a position bought at a sale of the supplier that is not in the panel's list
# (supplier_sale) — no bonus nor discount of the brand, ЕЖ stays (calc_terms.profit_parts, `clearance`). Shown «было → станет»
# before the click, the journal of the order and the audit keep it, the same button takes it off. A sold order: its sale line gets the
# new money (_reprice_sale); a closed period: refused (_purchase_sale_line).

def sale_mark_preview(conn, card: dict) -> Dict[int, dict]:
    """{item id: {"on": marked now, "was" / "will": the bonus of the brand now / after the click, "profit_was" / "profit_will"}}
    (item_money on the order's day). The card shows the bonus (the card shows no profit); the audit keeps the profit too."""
    pricing = calc_terms.pricing_of(conn)
    day = calc_terms.order_day(conn, card)
    out = {}
    for item in card["items"]:
        if float(item.get("supplier_price") or 0) <= 0:
            continue
        on = int(item.get("sale_mark") or 0) == 1
        was = item_money(item, pricing, day)
        will = item_money(dict(item, sale_mark=0 if on else 1), pricing, day)
        out[item["id"]] = {"on": on, "was": round(was["bonus"], 2), "will": round(will["bonus"], 2),
                           "profit_was": round(was["margin"], 2), "profit_will": round(will["margin"], 2)}
    return out


def set_sale_mark(conn, item_id, on: bool, now: str, author: str, today: Optional[str] = None) -> dict:
    """The mark «Распродажа» of a position on (on=True) or off. {"changed", "was", "will"} (the profit of the position)."""
    _money_item(conn, item_id)
    _lock_item(conn, item_id)
    try:
        row = conn.execute("SELECT order_id, name, sale_mark, supplier_price FROM order_item WHERE id = ?", (item_id,)).fetchone()
        mark = 1 if on else 0
        if int(row[2] or 0) == mark:
            conn.rollback()
            return {"changed": False}
        card = get_card(conn, row[0])
        line = _purchase_sale_line(conn, card, int(item_id), today or now[:10])
        before = sale_mark_preview(conn, card).get(int(item_id)) or {}
        conn.execute("UPDATE order_item SET sale_mark = ? WHERE id = ?", (mark, item_id))
        if line is not None:
            item = line["item"]
            _reprice_sale(conn, card, line, float(item["supplier_price"]), _is_hand(item), bool(mark))
        add_event(conn, row[0], now, author, "purchase", "«%s»: %s%s" % (        # no sums: the journal of the order; the audit keeps them
            row[1], "отмечено «Распродажа» — без бонуса бренда, ЕЖ остаётся" if mark else "снята отметка «Распродажа» — снова с бонусом бренда",
            "; продажа пересчитана" if line is not None else ""))
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_item_sale_mark", json.dumps({
            "order": row[0], "item": int(item_id), "on": bool(mark), "было": before.get("profit_was"), "станет": before.get("profit_will"),
            "бонус_было": before.get("was"), "бонус_станет": before.get("will"),
            "sale": line["id"] if line is not None else None}, ensure_ascii=False)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"changed": True, "was": before.get("profit_was"), "will": before.get("profit_will")}


def refresh_purchase(conn, card_id, prices: Dict[str, float], source: str, now: str, author: str) -> int:
    """The purchase of the positions from WebMIM (prices: goods_id → the price of one). Keeps the hand ones, the positions WebMIM does not name and
    an order with a recorded sale (its money is in «Продажи» already). Returns how many positions changed."""
    conn.execute("UPDATE order_card SET id = id WHERE id = ?", (card_id,))     # the write lock first: a sale of a moment ago is seen (2026-12-14)
    if json.loads(_row(conn, card_id)["sale_ids"] or "[]"):
        conn.commit()                                                            # the lock is not held to the end of the request
        return 0
    changed = 0
    for item_id, goods_id, before in conn.execute("SELECT id, goods_id, supplier_price FROM order_item WHERE order_id = ? AND purchase_manual = 0 ORDER BY id",
                                                  (card_id,)).fetchall():
        price = prices.get(str(goods_id))
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not 0 < price <= 10_000_000 or float(price) == float(before):
            continue
        conn.execute("UPDATE order_item SET supplier_price = ? WHERE id = ?", (float(price), item_id))
        _purchase_audit(conn, now, author, card_id, item_id, float(before), float(price), source)
        changed += 1
    if changed:
        add_event(conn, card_id, now, author, "item", "Закупка обновлена по заказу WebMIM (%s): позиций %d" % (PURCHASE_SOURCES.get(source, source), changed))
    conn.commit()
    return changed


PURCHASE_SOURCES = {"unload": "выгрузка поставщика", "webmim_api": "API WebMIM", "manual": "вручную"}


def _from_oth(conn, item_id) -> bool:
    """A position «с ОТХ» (oth_sale): its pieces belong to an old order, only «Вернуть на ОТХ» gives them back."""
    return conn.execute("SELECT 1 FROM order_item_oth WHERE item_id = ? AND undone_at = ''", (item_id,)).fetchone() is not None


def _gave_oth(conn, item_id) -> Optional[int]:
    """The order holding tyres this position gave from «На ОТХ» (oth_sale), if any: «Вернуть на ОТХ» puts them back here."""
    row = conn.execute("SELECT t.order_id FROM order_item_oth t JOIN order_item i ON i.id = t.item_id WHERE t.from_item = ? AND t.undone_at = '' "
                       "AND i.qty >= 1 LIMIT 1", (item_id,)).fetchone()
    return row[0] if row else None


def _keep_removed(conn, item_id, now: str, author: str) -> None:
    """The position as it was, for the client's history (clients.purchases_view shows it «удалён»); goes back with a rollback of the removal."""
    cur = conn.execute("SELECT * FROM order_item WHERE id = ?", (item_id,))
    row = dict(zip([d[0] for d in cur.description], cur.fetchone()))
    conn.execute("INSERT INTO order_item_removed (item_id, order_id, name, qty, sale_unit, data, removed_at, removed_by) VALUES (?,?,?,?,?,?,?,?)",
                 (item_id, row["order_id"], row["name"], row["qty"], row["sale_unit"], json.dumps(row, ensure_ascii=False), now, author))


def remove_item(conn, item_id, now: str, author: str) -> None:
    old = _item_row(conn, item_id)
    _no_sale(conn, old["order_id"])
    if _from_oth(conn, item_id):
        raise OrderError("Это шины с ОТХ: нажмите «Вернуть на ОТХ», и они вернутся в свой заказ.")
    holder = _gave_oth(conn, item_id)
    if holder:
        raise OrderError("Шины этой позиции взяты с ОТХ в заказ №%d: удалить её нельзя, им некуда будет вернуться." % holder)
    before = _stage_gaps(conn, old["order_id"])
    _keep_removed(conn, item_id, now, author)
    conn.execute("DELETE FROM order_item WHERE id = ?", (item_id,))
    add_event(conn, old["order_id"], now, author, "item", "Удалено: %s" % old["name"])
    try:
        _guard_stage(conn, old["order_id"], before)
    except OrderError:
        conn.rollback()
        raise
    from . import oth_sale
    oth_sale.items_changed(conn, old["order_id"], now, author)          # only tyres «с ОТХ» left: their numbers
    conn.commit()


PLACED_CODES = ("placed", "moving", "at_point", SHIPPED, "oth", "done")


def _needs_placed(stage: dict, placed: Optional[dict]) -> bool:
    """«Заказ оформлен» and every stage after it need the data of placing; so does a user stage that stands after it."""
    if stage["code"] in PLACED_CODES:
        return True
    if stage["code"] in ("new", "talk", "wait", "cancel", "refused", "return", RETURN_AGREE, RETURN_GIVEN, FROM_POINT[0]):
        return False
    return placed is not None and placed.get("pipeline_id", stage.get("pipeline_id")) == stage.get("pipeline_id", placed.get("pipeline_id")) \
        and stage["position"] >= placed["position"]


def missing_for(card: dict, stage: dict, placed: Optional[dict] = None) -> List[str]:
    code, gaps = stage["code"], []
    if _needs_placed(stage, placed):
        if not any(int(i["qty"]) >= 1 for i in card["items"]):
            gaps.append("позиции")
        elif any(i["qty"] >= 1 and i["sale_unit"] <= 0 for i in card["items"]):
            gaps.append("цены продажи в позициях")
        if not card["point_id"]:
            gaps.append("точка")
        record = bool(card.get("oth_record")) and code in ("oth", "done")     # a record of storage: no client, the tyres are there; «Выполнено»:
        # «Продать» of the point sold them to a buyer from the street (order_oth.sell, the owner 2026-11-10); any other order needs its client
        if not card["delivery_date"] and not card.get("in_stock") and not record:       # the tyres lie at the point already (oth_sale.IN_STOCK)
            gaps.append("дата доставки")
        # a sale from «На ОТХ» (the owner 2026-12-04: «Продать» of the point and the office's «Выполнено» of the tyres of «На ОТХ» /
        # the agreement of the return, the rest of a partial issue among them): a buyer from the street may stay without a name and a phone
        sold_from_oth = code == "done" and (card.get("stage") or {}).get("code") in RETURN_STAGES
        if not card["client_phone"] and not record and not sold_from_oth:
            gaps.append("телефон клиента")
        if not card["client_name"] and not record and not sold_from_oth:
            gaps.append("имя клиента")
    if code == "wait":
        if not (card["client_name"] or card["client_phone"]):
            gaps.append("клиент (имя или телефон)")
        if not card.get("wants") and not str(card.get("wait_wish") or "").strip():     # a line, or the client's wishes in words (2026-11-26)
            gaps.append("что нужно клиенту")
    if code == SHIPPED and not (card.get("intercity") or {}).get("on"):
        gaps.append("доставка в другой город")                         # «Отправлен» is the courier of the transport company only
    if code == "cancel":
        if not card["cancel_reason"]:
            gaps.append("причина отмены")
    elif code == "return":
        if card["return_kind"] not in RETURN_KINDS:
            gaps.append("тип возврата")
        if not card["return_reason"]:
            gaps.append("причина возврата")
        if not float(card["return_amount"] or 0) > 0:
            gaps.append("сумма возврата")
    return gaps


def _fire_rules(conn, card_id, now: str, chain: tuple, of_point=None) -> None:
    """The rules of the stage a card has entered (`of_point`: only those of that point). A rule that breaks never takes the work with the card down."""
    try:
        from . import order_engine
        order_engine.fire_enter(conn, card_id, now, chain, of_point)
    except Exception:
        conn.rollback()
        logging.getLogger("tires_sync.orders").exception("rules of the stage failed for card %s", card_id)


RESERVE_DAYS = 3                                 # the point keeps the reservation three days from the day the goods arrive there
OTH_ENTERED = "На ОТХ: шины на точке, срока продажи нет"     # the owner 2026-10-30: whether they go back to the supplier is the owner's call
OTH_MARKS = ("На ОТХ: срок продажи до %", OTH_ENTERED)       # the record of entering «На ОТХ», before 2026-10-30 (with a date) and since
RESERVE_WAS = "Резерв был до %s"                             # the date cleared on entering «На ОТХ»: its column «Крайняя дата резерва» (order_oth.reserve_dates)


def _start_reserve(conn, card: dict, now: str, author: str) -> None:
    """The goods have arrived at the point: the reservation runs three days from today. A date the managers set in advance (the client asked
    for later) that is still ahead is kept; an old date left from an earlier stay is replaced."""
    today = now[:10]
    if (card.get("intercity") or {}).get("on"):                                # to another city: the courier takes it, no client comes
        conn.execute("UPDATE order_card SET reserve_until = '' WHERE id = ?", (card["id"],))
        add_event(conn, card["id"], now, author, "field", "Резерв: товар на точке, срок не ставится — заказ в другой город, его заберёт курьер ТК")
        return
    if card["reserve_until"] and card["reserve_until"] >= today:
        add_event(conn, card["id"], now, author, "field", "Резерв: товар на точке, срок до %s (задан заранее)" % card["reserve_until"])
        return
    until = (date.fromisoformat(today) + timedelta(days=RESERVE_DAYS)).isoformat()
    conn.execute("UPDATE order_card SET reserve_until = ? WHERE id = ?", (until, card["id"]))
    add_event(conn, card["id"], now, author, "field", "Резерв: товар на точке, срок до %s" % until)


def _start_oth(conn, card: dict, now: str, author: str) -> None:
    """The client refused and we bought the goods out: they lie at the point with no time to sell them (the owner 2026-10-30: whether they
    go back to the supplier is the owner's call). The reservation date left from «Товар на точке» says nothing about this stay: cleared.
    The client refused: the order is no longer theirs (order_oth.detach), the goods are our stock."""
    if card["reserve_until"]:
        add_event(conn, card["id"], now, author, "field", RESERVE_WAS % card["reserve_until"])
    conn.execute("UPDATE order_card SET reserve_until = '' WHERE id = ?", (card["id"],))
    add_event(conn, card["id"], now, author, "field", OTH_ENTERED)
    from . import order_oth
    order_oth.detach(conn, card, now, author)


def _leave_oth(conn, card: dict, stage: dict, now: str, author: str) -> None:
    """Out of «На ОТХ» into an open stage: the client came back and is linked again; into a closed one the order stays unlinked."""
    from . import order_oth
    order_oth.leave(conn, card, stage, now, author)


def _refuse_move(conn, card_id, now: str, author: str, why: str, journal: bool) -> OrderError:
    """A refused move: what came with it is rolled back; the refusal is a red record of the journal unless the caller keeps quiet."""
    conn.rollback()
    if journal:
        try:
            add_event(conn, card_id, now, author, "refused", "Перевод не выполнен: %s" % why)     # not «stage»: that kind means the card did move
            conn.commit()
        except sqlite3.Error:                                                   # a busy base must not hide the refusal itself
            conn.rollback()
            logging.getLogger("tires_sync.orders").warning("the refused move of card %s could not be noted in its journal", card_id)
    return OrderError(why)


def _sell_record(conn, card: dict, now: str, author: str, journal: bool, commit: bool) -> bool:
    """A record of storage moved to «Выполнено» by the office: the point's «Продать» (order_oth.sell) with the same checks (the act МХ-3, the
    tyres given back to the supplier, the return agreed: the owner 2026-11-10), the same question answered, the rules of «Выполнено» without the client's messages, and the
    same «Отменить» of the point; «История точки» has the sale by its author. A refusal is a red record of the journal, as any refused move."""
    from . import order_oth, point_log
    if not commit:
        raise _refuse_move(conn, card["id"], now, author, "Запись хранения переводится в «Выполнено» только продажей с ОТХ, отдельным действием.", journal)
    if card["stage"].get("code") not in order_oth.RETURNING:
        raise _refuse_move(conn, card["id"], now, author, "Запись хранения закрывается в «Выполнено» только продажей с «%s» или «%s»: она на этапе «%s"
                           "»." % (stage_name(conn, "oth"), stage_name(conn, RETURN_GIVEN), card["stage"]["name"]), journal)
    outcome, answer, done = order_oth.sell(conn, card, author, now, office=True)
    if not done:
        if outcome.startswith(("уже ", "не перенесён")):                 # somebody moved it first: as any move made first by somebody
            return False
        raise _refuse_move(conn, card["id"], now, author, "запись хранения закрывается в «Выполнено» как «Продать» точки. " + answer, journal)
    point_log.record(conn, now, author, card["point_id"], "oth_sold", card["id"], outcome + " (офис: перевод в «Выполнено»)")
    point_log.remember(conn, card, "oth_sold", card["point_id"], author, now)
    return True


UNAGREED_LINE = "Вернули поставщику без согласования (исключение офиса). Причина: %s"
SALE_RETURN = ("По заказу записана продажа: заказ не может быть и продан, и возвращён поставщику. Сначала отмените продажу "
               "(«Продажа и расчёты» → «Отменить продажу»), потом оформляйте возврат.")
DONE_EMPTY = ("В заказе нет позиций: «Выполнено» без состава не ставится. Добавьте позиции; если заказ правда выполнен так, напишите "
              "в карточке «Комментарий: почему так» — он сохранится в журнале заказа.")
DONE_EMPTY_LINE = "Конфликт: «Выполнено» без позиций не поставлено. Комментарий: %s"
UNAGREED_HINT = (" Шины поставщику без согласования не отдавайте. Если уже отдали — сообщите офису: он оформит возврат как исключение "
                 "с причиной.")


def note_done_empty(conn, card_id, now: str, author: str, comment: str) -> None:
    """«Комментарий: почему так» of an order with no positions the office wanted «Выполнено» (the owner 2026-11-28): a conflicting action
    of the order's journal (red) and of the audit; the order is not moved."""
    text = " ".join(str(comment or "").split())[:500]
    if not text:
        raise OrderError("Напишите, почему заказ выполнен без позиций.")
    card = get_card(conn, card_id)
    if card["items"]:
        raise OrderError("В заказе уже есть позиции: переведите его в «Выполнено» обычным способом.")
    add_event(conn, card_id, now, author, "field", DONE_EMPTY_LINE % text, level="red")
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_done_empty", json.dumps(
        {"order": int(card_id), "comment": text}, ensure_ascii=False)))
    conn.commit()


POINT_RETURNED = "точка уже отдала шины поставщику (её отметка «Возврат отдал»), без согласования"


def _point_returned(conn, card: dict) -> bool:
    """The point said «Возврат отдал» on this stay (order_manager.returned: its line, the amount left to the office)."""
    from . import order_manager
    return conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'point' AND text = ? AND at >= ? LIMIT 1",
                        (card["id"], order_manager.RETURN_LINE, card["entered_at"] or "")).fetchone() is not None


def unagreed_return(conn, card: dict) -> Optional[str]:
    """Why the order may not go to «Вернули поставщику» now (the owner 2026-11-28: a return is agreed with the supplier first —
    «Согласование возврата» → «На возврат» → «Вернули поставщику»); None: it may. «На возврат» was agreed on its way in; «На ОТХ» with
    an agreed return (the act of the point, an agreement made before the stage of 2026-11-17) too; «Выполнено» / «Отправлен в ТК» are a
    client's return after the sale (the office sees the warning about the sale)."""
    code = card["stage"].get("code")
    if code in ("return", RETURN_GIVEN) or card["stage"].get("kind") == "won":
        return None
    if code == RETURN_AGREE:
        return "Сначала согласуйте возврат и подтвердите передачу шин поставщику." + UNAGREED_HINT
    if code == "oth":
        from . import order_oth
        if (order_oth.return_plan(conn, card["id"]) or {}).get("agreed_at"):
            return None
        return ("Шины на «%s»: сначала согласуйте возврат с поставщиком («%s» → «%s»)." % (
            card["stage"].get("name") or "На ОТХ", stage_name(conn, RETURN_AGREE), stage_name(conn, RETURN_GIVEN))) + UNAGREED_HINT
    return ("Вернуть шины поставщику можно только после согласования: «%s» → «%s» → «%s»." % (
        stage_name(conn, RETURN_AGREE), stage_name(conn, RETURN_GIVEN), stage_name(conn, "return"))) + UNAGREED_HINT


def move_card(conn, card_id, stage_id, now: str, author: str, changes: Optional[dict] = None, chain: tuple = (), fire_rules: bool = True,
              journal: bool = True, commit: bool = True, oth_split: bool = True, oth_sold: bool = False,
              internal_return_restore: bool = False, return_exception: str = "", rest_paid: bool = False) -> bool:
    """Move a card to a stage. The fields that come with the move are saved first; the move itself needs the stage's required data.
    `fire_rules=False` (the bulk move) leaves the rules of the new stage asleep: no task, no message for hundreds of cards at once.
    A refusal goes to the journal as a red record; not with `journal=False` (the bulk move) and not for a rule (`chain` is given only by the
    rules: their task writes its own red «…: ошибка (…)», one record is enough). `commit=False`: in the caller's transaction (order_merge),
    nothing saved and no rule fired; a refusal or a move made first by somebody rolls the caller's transaction back.
    A client's order that goes to «На ОТХ» is cancelled and its tyres become a record of storage (oth_storage, the owner 2026-11-10);
    `oth_split=False`: the order itself goes back there (an undo, «Вернуть на ОТХ» of an order that stood there before).
    A record of storage goes to «Выполнено» by any way (the board, the card, the bulk move, a chat, a rule) only as the point's «Продать»
    (order_oth.sell, the owner 2026-11-10: the office and the point never part); `oth_sold`: the move made by that sale itself.
    «Вернули поставщику» only after the agreement with the supplier (the owner 2026-11-28): «Согласование возврата» → «На возврат» →
    «Вернули поставщику» (unagreed_return); `return_exception`: the office's reason for an exception, written to the journal and the audit.
    «Частичная оплата» (order_prepay, the owner 2026-12-14): an order with the client's debt goes to «Выполнено» only with `rest_paid` — the
    person confirmed the rest was got from the client (the point's «Выдал», «Частично», the office); the sale takes it as paid at the point."""
    stage = get_stage(conn, stage_id)
    changed = update_card(conn, card_id, changes, now, author, commit=False, link_client=False) if changes else []   # not saved until
    card = get_card(conn, card_id)                                                                               # the move is allowed
    phoned = "client_phone" in changed
    if card["stage_id"] == stage["id"]:
        if phoned and stage["code"] not in RETURN_STAGES:
            _attach_client(conn, card_id, now, author)
        if commit:
            conn.commit()                                                       # no move, but the fields that came are kept
        return False
    journal = journal and not chain
    from . import oth_storage
    if stage["code"] == "done" and card["stage"].get("code") == "oth":
        from . import order_oth
        if order_oth.agreeing(conn, card):
            raise _refuse_move(conn, card_id, now, author,
                               "Сначала отмените согласование возврата с поставщиком и снимите отметку с шин.", journal)
    if stage["code"] == "done" and not oth_sold and oth_storage.is_record(conn, card_id):
        return _sell_record(conn, card, now, author, journal, commit)
    if stage["code"] == "done":
        from . import order_prepay
        rest = order_prepay.debts(conn, [card_id]).get(card_id)
        if rest and not rest_paid:
            raise _refuse_move(conn, card_id, now, author, order_prepay.rest_text(conn, card_id, rest), journal)
        if rest:
            add_event(conn, card_id, now, author, "field", "Остаток %s ₽ получен от клиента при выдаче (подтверждено)" % order_prepay.rub(rest))
    twice = oth_storage.why_not_move(conn, card, stage)                     # the same tyres never on «На ОТХ» twice (the review 2026-11-10)
    if twice:
        raise _refuse_move(conn, card_id, now, author, twice, journal)
    if stage["code"] == RETURN_GIVEN and card["stage"].get("code") != RETURN_GIVEN and not internal_return_restore:
        from . import order_oth
        if order_oth.return_plan(conn, card_id) is None:
            raise _refuse_move(conn, card_id, now, author, "Сначала согласуйте возврат с поставщиком на этапе «%s»." % stage_name(conn, RETURN_AGREE), journal)
    if stage["code"] == RETURN_AGREE and card["stage"].get("code") not in RETURN_STAGES and not internal_return_restore:
        raise _refuse_move(conn, card_id, now, author, "Сначала переведите шины на этап «%s»." % stage_name(conn, "oth"), journal)
    gaps = missing_for(card, stage, _placed_stage(conn, stage))
    if gaps:
        raise _refuse_move(conn, card_id, now, author, "Чтобы перейти в «%s», заполните: %s." % (stage["name"], ", ".join(gaps)), journal)
    unsold = (bool(card["sale_ids"]) and stage["kind"] not in ("won", "closed") and card["stage"].get("kind") == "won"
              and _reversible_in_move(conn, card))
    if card["sale_ids"] and stage["kind"] not in ("won", "closed") and not unsold:
        closed = closed_sale_text(conn, card, now[:10])
        raise _refuse_move(conn, card_id, now, author, closed or "По заказу записана продажа: сначала сторнируйте её, потом переносите заказ.", journal)
    if stage["code"] == "return" and card["stage"].get("code") != "return" and card["sale_ids"]:
        raise _refuse_move(conn, card_id, now, author, SALE_RETURN, journal)          # sold or returned, never both (the owner 2026-11-28)
    if stage["code"] == "done" and not card["items"]:
        raise _refuse_move(conn, card_id, now, author, DONE_EMPTY, journal)           # no «Выполнено» without positions (the owner 2026-11-28)
    exception = str(return_exception or "").strip()[:300]
    unagreed = None if internal_return_restore or stage["code"] != "return" else unagreed_return(conn, card)
    if unagreed and not exception and _point_returned(conn, card):
        exception = POINT_RETURNED                                          # the point gave the tyres already: the old way stays, noted
    if unagreed and not exception:
        raise _refuse_move(conn, card_id, now, author, unagreed, journal)
    requested_stage = stage["code"]
    reason = (changes or {}).get("cancel_reason") or card.get("cancel_reason") or ""
    from . import point_arrival
    # «точка не передала статус» (the owner 2026-11-27): a mark of its own, set by the reason given with this move (never found in an old
    # text), kept while the tyres wait (cancel, «На ОТХ», the return), taken off when the order is back in work (the review 2026-11-27)
    no_status = point_arrival.no_status_move(conn, card_id, card["stage"].get("code"), stage["code"], stage["kind"],
                                             (changes or {}).get("cancel_reason"))
    from . import clients
    # «Неблагонадёжный» (the owner 2026-11-28): decided now (the way to «На ОТХ» unlinks the client), written only once the move is made;
    # never taken off when the order is back in work (the owner 2026-11-28: a person takes the tag off by hand)
    # «точка не передала статус» to «Отмена»: the point's fault, no mark; the tyres to «На ОТХ» (the owner 2026-11-28): the client did not buy, the mark
    refusal = (not no_status or requested_stage == "oth") and _closes_not_bought(conn, card, requested_stage, reason)
    refused_client = clients.client_of_order(conn, card_id) if refusal else None
    if unsold:                                     # back from «Выполнено» (the owner 2026-12-01): its sale is reversed in this move's transaction
        _reverse_in_move(conn, card, stage, now, author)
        card = dict(card, sale_ids=[])
    stored = None                                                           # the record of storage this move makes (the owner 2026-11-10)
    try:
        if oth_split and stage["code"] == "oth" and card["stage"].get("code") not in RETURN_STAGES and oth_storage.splits(conn, card):
            made = oth_storage.split(conn, card, stage, now, author)        # the client's order is cancelled, its tyres are the record's
            stored, stage = made["record"], made["stage"]
            card = dict(get_card(conn, card_id), stage=card["stage"])
        elif stage["code"] == "oth" and oth_storage.cancelled_by_mistake(conn, card):
            oth_storage.reopen(conn, card, now, author)                     # the office's wrong «Отмена» of a record (the owner 2026-11-10)
        elif stage["kind"] == "open" and stage["code"] not in RETURN_STAGES and oth_storage.is_record(conn, card_id):
            raise OrderError("Это запись хранения (шины без клиента): её шины берёт новый заказ («Взять с ОТХ», «Новый клиент») "
                             "или прежний клиент («Вернуть заказ клиенту»).")
        elif card["stage"].get("code") == "cancel" and stage["kind"] == "open" and oth_storage.record_of(conn, card_id) is not None:
            if stage["code"] != "at_point":
                raise OrderError("Заказ отменён переводом на ОТХ: вернуть его клиенту можно только на этап «%s»." % stage_name(conn, "at_point"))
            oth_storage.restore(conn, card_id, now, author)                 # the same client is back: the numbers and the tyres are the order's again
            card = dict(get_card(conn, card_id), stage=card["stage"])
    except OrderError as err:
        raise _refuse_move(conn, card_id, now, author, str(err), journal) from None
    except Exception:                                                       # any other failure of the split: nothing of it is left to commit
        conn.rollback()
        raise
    if stage["kind"] == "lost":
        from . import oth_sale
        held = oth_sale.holds(conn, card_id)                                    # the tyres taken from «На ОТХ» would be lost with the order
        if held:
            raise _refuse_move(conn, card_id, now, author, oth_sale.holds_text(held, oth_sale.why_not(conn, card) is None), journal)
    keep_sale = "" if stage["kind"] in ("won", "closed") else " AND sale_ids = '[]'"         # the same rule in SQL: a sale recorded a moment ago counts
    cur = conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ?, updated_at = ? WHERE id = ? AND stage_id = ?" + keep_sale,
                       (stage["id"], now, now, card_id, card["stage_id"]))
    if cur.rowcount != 1:                         # somebody moved it first
        conn.rollback()
        return False
    add_event(conn, card_id, now, author, "stage", "Этап: «%s» → «%s»" % (card["stage"]["name"], stage["name"]))
    if unagreed:                                                            # the office's exception (the owner 2026-11-28): the reason is kept
        add_event(conn, card_id, now, author, "field", UNAGREED_LINE % exception, level="yellow")
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "return_unagreed", json.dumps(
            {"order": int(card_id), "from": card["stage"].get("name") or "", "reason": exception}, ensure_ascii=False)))
    if refusal and refused_client is not None:                              # «Неблагонадёжный»: only once the move is made (the review #102)
        clients.mark_order_refusal(conn, card_id, now, author, client=refused_client)
    from . import point_arrival
    kept = point_arrival.frozen(conn, [card_id] + point_arrival._upstream(conn, int(card_id)))     # a fee of a closed period (2026-12-04)
    point_arrival.moved(conn, card_id, card["stage"].get("code"), stage["code"], now, author, stage["kind"])   # the tyres the point got (2026-11-25)
    closed = point_arrival.frozen_changed(conn, kept, now[:10]) if kept else None
    if closed:
        raise _refuse_move(conn, card_id, now, author, closed, journal)
    for (refused,) in conn.execute("SELECT e.id FROM order_event e WHERE e.order_id = ? AND e.kind = 'refused' AND e.level = 'red' AND NOT EXISTS ("
                                   "SELECT 1 FROM order_event_ack a WHERE a.event_id = e.id AND a.login = ?)", (card_id, order_alerts.EVERYBODY)).fetchall():
        order_alerts.resolve(conn, refused, now, author)                       # the card moved: its refused moves are no longer a cause to act
    if stage["code"] == "at_point":
        if card["stage"].get("code") in RETURN_STAGES:
            card = dict(card, reserve_until="")                                 # back from «На ОТХ»: a date of an old stay is not a reservation
        from . import order_arrive
        if not order_arrive.waiting(conn, card_id):                              # «Получил частично»: it starts when the rest comes (released)
            _start_reserve(conn, card, now, author)
        elif card["reserve_until"] and card["reserve_until"] < now[:10]:         # an old date must not end it meanwhile
            conn.execute("UPDATE order_card SET reserve_until = '' WHERE id = ?", (card["id"],))
    elif stage["code"] == "oth":
        _start_oth(conn, card, now, author)
    if card["stage"].get("code") in ("placed", "moving") and stage["code"] not in ("placed", "moving"):
        from . import order_arrive
        order_arrive.released(conn, card_id, now, author)       # the rest of «Получил частично» came: the first part's reservation starts
    _leave_oth(conn, card, stage, now, author)
    was_code = card["stage"].get("code")
    if was_code in (RETURN_AGREE, RETURN_GIVEN) and stage["code"] in (RETURN_AGREE, RETURN_GIVEN):
        from . import order_oth
        order_oth.carry_question(conn, card, now)
    if (was_code in RETURN_STAGES and stage["code"] not in RETURN_STAGES) or (was_code in (RETURN_AGREE, RETURN_GIVEN) and stage["code"] == "oth"):
        from . import order_oth
        order_oth.left_return(conn, card_id, stage, now, author)
    from_oth = card["stage"].get("code") == "oth"
    after_oth = from_oth or (card["stage"].get("kind") != "open" and conn.execute(          # «На ОТХ», then a finished stage, then open again
        "SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'field' AND (text LIKE ? OR text = ?) LIMIT 1", (card_id,) + OTH_MARKS).fetchone())
    if stage["code"] not in RETURN_STAGES:                              # the client of the phone, after the stage's own linking:
        unlinked = bool(after_oth) and conn.execute("SELECT 1 FROM client_order WHERE order_id = ?", (card_id,)).fetchone() is None
        if (phoned or unlinked) if stage["kind"] == "open" else (phoned and not from_oth):
            _attach_client(conn, card_id, now, author)                          # a new phone, or one typed on «На ОТХ» (review of З15);
                                                                                # an order left unlinked on purpose elsewhere stays so,
                                                                                # a finished stage after «На ОТХ» stays unlinked
    if _needs_placed(stage, _placed_stage(conn, stage)) and not _needs_placed(card["stage"], _placed_stage(conn, card["stage"])):
        from . import order_sheet
        order_sheet.enroll(conn, card_id, now)            # placed now (not a later move of an order placed before): its rows go to the Google table
    if not commit:                                         # in the caller's transaction (order_merge): it saves, no rule wakes
        return True
    conn.commit()
    if stage["kind"] == "won" and stored is None:  # «Выполнено» / «Отправлен в ТК»: the sale written by itself (the owner 2026-12-01)
        from . import order_autosale
        order_autosale.on_enter(conn, card_id, now, author)
    from . import order_call                     # an order without an Avito chat: «Позвонить…» to its responsible (the owner 2026-11-12)
    order_call.moved(conn, card_id, card["stage"].get("code"), stage["code"], now, make=fire_rules)
    from . import refund_remind                  # the client paid and the order left work / came back (the owner 2026-12-16)
    refund_remind.after(conn, [card_id], now)
    if fire_rules and stored is not None:
        _fire_rules(conn, stored, now, ())      # the rules of «На ОТХ» are the record's; none of «Отмена»: the client is written nothing
    elif fire_rules:
        _fire_rules(conn, card_id, now, chain)
    if fire_rules:                               # «Копия событий заказа в ВК точки» (the owner 2026-12-25): never raises
        from . import order_vk_copy
        order_vk_copy.on_moved(conn, card_id, card["stage"].get("code"), requested_stage, now, author, refusal=refusal, reason=reason)
    return True


def _seconds_on_stage(entered_at: str, now: datetime) -> float:
    try:
        return max((now - datetime.fromisoformat(entered_at)).total_seconds(), 0.0)
    except ValueError:
        return 0.0


def stage_since(conn, card: dict) -> str:
    """The moment shown as the day of the card's stage: entered_at, or for an order the migration of 2026-11-03 moved, the moment it really
    came (order_oth.migrated_since). Display only: the timers count from entered_at."""
    from . import order_oth
    return order_oth.migrated_since(conn).get(card["id"], card["entered_at"])


def stage_day(entered_at) -> str:
    """The day the card came to its stage, "2026-11-04" (the stamps of the orders are Moscow time, as for _seconds_on_stage); "" with no such moment."""
    try:
        return datetime.fromisoformat(entered_at).date().isoformat()
    except (TypeError, ValueError):
        return ""


BOARD_PHONE = re.compile(r"\+?[\d\s()\-.]+")          # a query of ten digits and more written so is a phone (search.py too)


def board_query(query: str) -> tuple:
    """The search of the board (and of the top bar, search.py): (the words in lower case, the digits, the number of an order — «123», «№123»,
    «#123», «заказ 123» — or None, the last ten digits when the query is a phone: +7, 8, brackets, spaces, or "")."""
    text = " ".join(str(query or "").split())
    needle, digits = text.lower(), re.sub(r"\D", "", text)
    found = re.fullmatch(r"(?:№|#|заказ\s*)?\s*(\d{1,9})", needle)
    phone = digits[-10:] if len(digits) >= 10 and BOARD_PHONE.fullmatch(text) else ""
    return needle, digits, int(found.group(1)) if found else None, phone


SIZE_NOISE = re.compile(r"[\s/\-.,·№r+()×*xх]")


def size_key(text: str) -> str:
    """A text for the search by size (the owner 08.11, the prototype of the audit): lower case, «ё» as «е», no spaces, slashes, dots, «R»,
    «×» — «185/65 R15», «185/65R15» and «185 65 15» are all «1856515»."""
    return SIZE_NOISE.sub("", str(text or "").lower().replace("ё", "е"))


def board_matches(wanted: tuple, card_id: int, name: str, phone: str, first_item: str, webmim_number: str = "", transfer_number: str = "",
                  articles: tuple = (), items: tuple = ()) -> bool:
    """The order fits the search of the board (board_query): a number finds that order, the order with that number of WebMIM (or a phone with
    those digits, or a transfer number ending in them, four and more), not every order with the digit; words find the client's name or the
    first position, six characters and more the transfer number as typed («26R-004417», the owner 2026-10-29: never every «26R» of the year); three digits and more find the phone; a whole phone
    (the last ten digits) finds it written in any way. `articles`: the supplier's codes of every position of the order (board_articles; the owner
    2026-11-02) — the whole code in any case, or four characters and more of it, a number too. `items`: the names of every position of the order
    (the owner 08.11: the search finds an order by any of its positions and by a size written in any way — size_key; a query of digits only
    stays a number: «1856515» finds the order with that WebMIM number, never a size)."""
    needle, digits, number, phone10 = wanted
    if not needle:
        return True
    if any(needle == a or (len(needle) >= 4 and needle in a) for a in articles):
        return True
    phone_digits = re.sub(r"\D", "", phone)
    if phone10 and phone10 in phone_digits:
        return True
    transfer = transfer_number.lower().strip()
    if number is not None:                       # nine digits at most: a WebMIM number of ten and more is read as a phone (they are of seven)
        return (card_id == number or (len(digits) >= 4 and digits in phone_digits)
                or bool(webmim_number and re.sub(r"\D", "", webmim_number) == digits)
                or bool(transfer and len(digits) >= 4 and re.sub(r"\D", "", transfer).endswith(digits)))
    if webmim_number and needle == webmim_number.lower().strip():         # «123О»: the cancelled order of a client whose tyres went to «На ОТХ»
        return True
    hay = " ".join([name.lower(), first_item.lower()] + [str(i).lower() for i in items])
    if needle in hay or (len(digits) >= 3 and digits in phone_digits) or (len(needle) >= 6 and needle in transfer):
        return True
    key = size_key(needle)                                         # a size or a model with its size, written in another way
    return len(digits) >= 2 and len(key) >= 4 and any(key in size_key(i) for i in (first_item,) + tuple(items))


def board_articles(conn) -> Dict[int, tuple]:
    """The supplier's codes of the positions of every order in lower case, for board_matches (the code, else the goods id; never a point's tyre)."""
    found: Dict[int, tuple] = {}
    for order_id, code, goods_id in conn.execute("SELECT order_id, code, goods_id FROM order_item ORDER BY id"):
        article = " ".join(str(code or (goods_id if goods_id != POINT_GOODS else "") or "").split()).lower()
        if article:
            found[order_id] = found.get(order_id, ()) + (article,)
    return found


ORIGIN_NO_ACCOUNT = "Без аккаунта"
ORIGIN_OTHER = "Не с аккаунта точки"         # the owner 2026-10-29: the point never sees an account's name (it was the name, 2026-10-22)
ORIGIN_HINT = "Заказ не с аккаунта Авито вашей точки: только принять и выдать"


ACCOUNT_SHOWN = "аккаунт Авито"


def account_tags(conn) -> set:
    """The tags chat_deals._account_tag makes of the Avito accounts' names (spaces folded, cut to MAX_TAG), in lower case."""
    return {" ".join(str(r[0]).split())[:MAX_TAG].lower() for r in conn.execute("SELECT name FROM account WHERE name != ''")}


def account_names(conn) -> set:
    """The names of the Avito accounts without_account_names puts out: as saved, cut as a tag, and the cabinet's own name."""
    names = {" ".join(str(r[0]).split()) for r in conn.execute("SELECT name FROM account WHERE name != ''")}
    names |= {n[:MAX_TAG].strip() for n in names}                       # the tag of a long name is cut (chat_deals._account_tag)
    from . import connections
    return names | connections.avito_names(conn)                         # the cabinet's own name, as the panel shows it (2026-10-30)


def without_account_names(conn, text: str, names: Optional[set] = None) -> str:
    """A text a manager of a point reads (the journal of the order, a row of the bell, the comment) with the names of the Avito accounts put
    out (the owner 2026-10-29: a point never sees an account's name): a whole word or phrase, in any case; never a piece of a word.
    `names`: account_names read once for many texts."""
    text = str(text or "")
    names = account_names(conn) if names is None else names
    for name in sorted(names, key=len, reverse=True):
        if len(name) >= 2 and name.lower() in text.lower():
            text = re.sub(r"(?<!\w)%s(?!\w)" % r"\s+".join(re.escape(w) for w in name.split()), ACCOUNT_SHOWN, text, flags=re.I)
    return text


def origin_labels(conn, point_id, card_ids) -> Dict[int, dict]:
    """The orders of a point that did not come from the point's own Avito account (the owner 2026-10-22: the point only receives them and
    hands them over): {order: {"account": the name of the account of its earliest chat ("" without a chat), "text": the badge — the
    account's name (the owner: «название аккаунта авито») or «Без аккаунта», "hint": what it means}}. An order with a chat of the point's
    account (point.avito_account_id) is the point's own and has no label; a point without an account has none of its own."""
    ids = sorted({int(i) for i in card_ids})
    if not ids:
        return {}
    row = conn.execute("SELECT avito_account_id FROM point WHERE id = ?", (point_id,)).fetchone()
    own = row[0] if row else None
    chats_of: Dict[int, list] = {}
    for order_id, account_id, name in conn.execute(
            "SELECT c.order_id, c.account_id, COALESCE(a.name, '') FROM avito_chat c LEFT JOIN account a ON a.id = c.account_id "
            "WHERE c.order_id IN (%s) ORDER BY c.id" % ",".join("?" * len(ids)), ids):
        chats_of.setdefault(order_id, []).append((account_id, name))
    labels = {}
    for card_id in ids:
        found = chats_of.get(card_id, [])
        if own is not None and any(account == own for account, _ in found):
            continue
        labels[card_id] = {"account": "", "text": ORIGIN_OTHER if found else ORIGIN_NO_ACCOUNT, "hint": ORIGIN_HINT}   # never the account's name
    return labels


def client_words(event: dict) -> bool:
    """A record of the journal that quotes the client (chats: «Клиент написал…», «Клиент звонил…»)."""
    return event.get("kind") == "chat" and str(event.get("text") or "").startswith(("Клиент написал", "Клиент звонил"))


EMPTY_SQL = ("c.client_name = '' AND c.client_phone = '' AND c.avito_chat = '' AND NOT EXISTS (SELECT 1 FROM order_item i WHERE i.order_id = c.id) "
             "AND NOT EXISTS (SELECT 1 FROM order_want w WHERE w.order_id = c.id) AND NOT EXISTS (SELECT 1 FROM avito_chat a WHERE a.order_id = c.id)")


def move_to_pipeline(conn, card_id, pipeline_id, now: str, author: str) -> dict:
    """«Перенести в воронку» (the owner 2026-12-01). An order on a stage with a role goes to the stage of the same role of the funnel
    `pipeline_id`: the role is the same, so the money, the points and the Google table see no change (its time on the stage is kept, no
    rule of a stage fires); an order on an own stage (no role) goes to the first stage of the funnel by an ordinary move. Returns the stage."""
    target = get_pipeline(conn, pipeline_id)
    card = get_card(conn, card_id)
    if card["stage"]["pipeline_id"] == target["id"]:
        raise OrderError("Заказ уже в этой воронке.")
    role = card["stage"]["role"]
    if not role:
        stage = _first_stage(conn, target["id"])
        move_card(conn, card_id, stage["id"], now, author)
        return stage
    stage = role_stage(conn, role, pipeline_id=target["id"])
    if role == "from_point" and (stage is None or stage["pipeline_id"] != target["id"]):
        stage = role_stage(conn, "new", pipeline_id=target["id"])   # «Передано с точки» is «Воронка 1»'s only: the first stage there (2026-12-04)
    if stage is None or stage["pipeline_id"] != target["id"]:
        raise OrderError("В воронке «%s» нет этапа с ролью «%s»." % (target["name"], role_info(role)[0]))
    if conn.execute("UPDATE order_card SET stage_id = ?, updated_at = ? WHERE id = ? AND stage_id = ?",
                    (stage["id"], now, card_id, card["stage_id"])).rowcount != 1:
        conn.rollback()
        raise OrderError("Заказ только что перенесли: обновите страницу.")
    add_event(conn, card_id, now, author, "pipeline", "Заказ перенесён в воронку «%s»: этап «%s» → «%s» (%s, правила не меняются)."
              % (target["name"], card["stage"]["name"], stage["name"], "та же роль" if stage["role"] == role else "первый этап"), level="grey")
    conn.commit()
    return stage


def empty_ids(conn) -> set:
    """The empty orders of «Новый заказ» (the review 2026-11-26): «Новый заказ» of «Заказы» makes the card at once; until a name, a phone,
    a chat, a position or a line «Что нужно клиенту» is in it, it is on no board and in no count of the analytics."""
    return {r[0] for r in conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'new' AND " + EMPTY_SQL)}


def board(conn, now: datetime, point_id: Optional[int] = None, tag: str = "", query: str = "", with_sums: bool = True, returning: str = "",
          pipeline_id: int = DEFAULT_PIPELINE) -> dict:
    """The board: the cards by stage with their sums of sale, the columns' sums and «Сумма в работе»; `with_sums=False` (the manager of a point,
    the owner 2026-10-26): every sum is None — not counted, not given. A card of «На возврат» has its label (order_oth.label_of);
    `returning` (order_oth.FILTERS: «agree», «agreed»; the owner 2026-11-03) keeps only the cards of «На возврат» in that state.
    `pipeline_id`: the funnel shown (the owner 2026-12-01; «Воронка 1» by default), its stages are the columns."""
    stages = list_stages(conn, pipeline_id)
    names = {p["id"]: p["name"] for p in points_store.list_points(conn)}
    sums: Dict[int, float] = {}
    first: Dict[int, str] = {}
    count: Dict[int, int] = {}
    item_names: Dict[int, tuple] = {}
    for order_id, name, qty, sale_unit in conn.execute("SELECT order_id, name, qty, sale_unit FROM order_item ORDER BY id"):
        sums[order_id] = sums.get(order_id, 0.0) + qty * sale_unit
        count[order_id] = count.get(order_id, 0) + 1
        item_names[order_id] = item_names.get(order_id, ()) + (name,)
        first.setdefault(order_id, "%s × %d" % (name, qty))
    wanted = board_query(query)
    articles = board_articles(conn) if wanted[0] else {}
    columns = {s["id"]: {"stage": s, "count": 0, "sum": 0.0, "cards": []} for s in stages}
    summary = {"open": 0, "overdue": 0, "new_today": 0, "sum_open": 0.0}
    rows = conn.execute("SELECT id, stage_id, client_name, client_phone, point_id, delivery_date, tags, created_at, entered_at, webmim_number, "
                        "wait_wish, wait_analogs, wait_other_sizes FROM order_card ORDER BY id DESC").fetchall()
    from . import oth_sale, order_oth, order_sheet
    stocked = oth_sale.in_stock_ids(conn)                                       # no date of delivery: «Товар в наличии на точке» (open stages only)
    plans = order_oth.plans(conn)                                               # the labels of «На возврат» (2026-11-03)
    on_oth = order_oth.reserve_dates(conn)                                      # the dates of «На ОТХ» and «На возврат» (2026-11-04)
    intercity = {r[0] for r in conn.execute("SELECT order_id FROM order_intercity WHERE enabled = 1")}     # «В другой город» (2026-11-02)
    since = order_oth.migrated_since(conn)                                      # the day of the stage of a migrated order (2026-11-06)
    gone = unlinked_orders(conn)                                                # «На возврат» and after: «клиента нет» (the owner 2026-11-09)
    blank = empty_ids(conn)                                                     # an empty «Новый заказ»: not on the board (2026-11-26)
    for cid, sid, name, phone, pid, delivery, tags, created, entered, webmim, wish, analogs, other_sizes in rows:
        if sid not in columns or cid in blank:
            continue
        tag_names = tag_list(tags)
        if point_id and pid != point_id:
            continue
        if tag and tag not in tag_names:
            continue
        if not board_matches(wanted, cid, name, phone, first.get(cid, ""), webmim or "", articles=articles.get(cid, ()), items=item_names.get(cid, ())):
            continue
        stage = columns[sid]["stage"]
        state = order_oth.state_of(plans.get(cid)) if stage["code"] in (RETURN_AGREE, RETURN_GIVEN) else ""
        if returning and (state or "-") != returning and not (returning == order_oth.AGREED and state == order_oth.SIGNED):
            continue
        seconds = _seconds_on_stage(entered, now)
        overdue = bool(stage["limit_hours"]) and stage["kind"] == "open" and seconds > stage["limit_hours"] * 3600
        total = round(sums.get(cid, 0.0), 2)
        items_text = first.get(cid, "") + (" +%d" % (count[cid] - 1) if count.get(cid, 0) > 1 else "")
        oth_title, oth_card = "", None
        if stage["code"] == "oth":                                              # a purchase of WebMIM, no client (2026-11-06)
            full = get_card(conn, cid)
            oth_title = order_sheet.mim_title(conn, full)
            oth_card = dict(order_sheet.mim_parts(conn, full), tyres=[{"name": i["name"], "qty": int(i["qty"])} for i in full["items"]])   # its lines (2026-11-07)
        columns[sid]["cards"].append({"id": cid, "client": oth_title or (NO_CLIENT if cid in gone else name or phone or "Без имени"), "oth_title": oth_title, "items_text": items_text, "point": names.get(pid, ""),
                                      "delivery_date": delivery, "in_stock": cid in stocked and stage["kind"] == "open", "sum": total if with_sums else None, "days": int(seconds // 86400), "stage_day": stage_day(since.get(cid, entered)), "overdue": overdue,
                                      "tags": tag_names, "intercity": cid in intercity, "webmim": webmim or "", "created": (created or "")[:10],
                                      "returning": order_oth.label_of(plans.get(cid)) if state else "", "oth_dates": on_oth.get(cid), "oth_card": oth_card,
                                      "wait_wish": (wish or "") if stage["code"] == "wait" else "", "wait_analogs": bool(analogs) and stage["code"] == "wait",
                                      "wait_other_sizes": bool(other_sizes) and stage["code"] == "wait"})
        columns[sid]["count"] += 1
        columns[sid]["sum"] = round(columns[sid]["sum"] + total, 2)
        if stage["kind"] == "open":
            summary["open"] += 1
            summary["sum_open"] = round(summary["sum_open"] + total, 2)
            summary["overdue"] += 1 if overdue else 0
        if created[:10] == now.date().isoformat():
            summary["new_today"] += 1
    if not with_sums:
        summary["sum_open"] = None
        for column in columns.values():
            column["sum"] = None
    return {"columns": [columns[s["id"]] for s in stages], "summary": summary}


def _sold_items(card: dict) -> List[dict]:
    """The positions «Записать продажу» sells, checked: a price of sale and a purchase in each."""
    sold = [it for it in card["items"] if int(it["qty"]) >= 1]       # a position emptied by «Взять с ОТХ» (oth_sale) has nothing to sell
    if not sold:
        raise OrderError("В заказе нет позиций: записывать нечего.")
    if any(it["sale_unit"] <= 0 for it in sold):
        raise OrderError("Укажите цены продажи во всех позициях заказа.")
    unknown = [it["name"] for it in sold if not float(it["supplier_price"]) > 0]      # a point tyre before its purchase: never a made-up profit
    if unknown:
        raise OrderError("Не указана закупка: «%s». Впишите «Закупка за 1 шт» в позиции и запишите продажу снова." % "», «".join(unknown))
    return sold


def record_sales(conn, card_id, day: str, now: str, author: str, today: str) -> List[int]:
    """One sale per position in «Продажи» (money as fixed in the order). Once only."""
    card = get_card(conn, card_id)
    if card["stage"]["kind"] != "won":
        raise OrderError("Продажу можно записать, когда заказ на успешном этапе («Выполнено»).")
    if card["sale_ids"]:
        raise OrderError("Продажа по этому заказу уже записана.")
    _sold_items(card)
    closed = sales_store._closed_text(conn, day, "запись продажи", today, "Запишите продажу датой первого открытого дня.")
    if closed:                                         # a closed period never changes (the audit 2026-12-04)
        raise OrderError(closed)
    point = card["point"]["name"] if card["point"] else ""
    claim = conn.execute("UPDATE order_card SET sale_ids = '[-1]', updated_at = ? WHERE id = ? AND sale_ids = '[]' AND stage_id = ?",
                         (now, card_id, card["stage_id"]))
    if claim.rowcount != 1:                                  # a second request got there first (two workers, a double press)
        raise OrderError("Продажа по этому заказу уже записывается или записана.")
    conn.commit()
    card = get_card(conn, card_id)          # read again after the claim: a purchase changed a moment ago is the one sold (2026-12-14);
    try:                                    # from now on a change of the purchase waits for the sale and counts it again
        sold = _sold_items(card)
    except OrderError:
        conn.execute("UPDATE order_card SET sale_ids = '[]' WHERE id = ?", (card_id,))      # give the claim back
        conn.commit()
        raise
    ids: List[int] = []
    terms_day = calc_terms.order_day(conn, card)                         # the brand's % in force on the order's day (as its card counts)
    try:
        for it in sold:
            ids.append(sales_store.add_sale(
                conn, day=day, goods_id=it["goods_id"], brand_key=it["brand_key"] or "-", season=it["season"], diameter=it["diameter"],
                name=it["name"], ad_kind="single", pieces=it["qty"], sale_total=float(it["sale_unit"]) * it["qty"],
                supplier_price=float(it["supplier_price"]), terms=it["terms"] or None, fee_pct=float(it["fee_pct"]), promo_pct=float(it["promo_pct"]),
                account_id=None, point=point, note="Заказ №%d" % card_id, now=now, author=author, today=today, source="order",
                point_id=card["point"]["id"] if card["point"] else None, terms_day=terms_day, hand=_is_hand(it),
                sale_mark=int(it.get("sale_mark") or 0) == 1))
    except Exception as err:
        for sale_id in ids:
            sales_store.reverse_sale(conn, sale_id, now, author, from_order=True)
        conn.execute("UPDATE order_card SET sale_ids = '[]' WHERE id = ?", (card_id,))      # give the claim back
        conn.commit()
        raise OrderError(str(err)) if isinstance(err, ValueError) else err
    conn.execute("UPDATE order_card SET sale_ids = ?, updated_at = ? WHERE id = ?", (json.dumps(ids), now, card_id))
    from . import oth_sale
    oth_sale.note_sales(conn, card, sold, ids)                          # the sales of the tyres taken from «На ОТХ»: at the old order's purchase
    add_event(conn, card_id, now, author, "sale", "Записана продажа: %d поз." % len(ids))
    conn.commit()
    return ids


def _sale_ids_of(conn, card: dict) -> List[int]:
    """The live sales of the order: its sale_ids, and for a record that never finished ([-1]) the ones written before the crash (by note)."""
    ids = [i for i in card["sale_ids"] if i > 0]
    if -1 in card["sale_ids"]:
        for (sale_id,) in conn.execute("SELECT id FROM sale WHERE note = ? AND source = 'order' AND reversed_at IS NULL", ("Заказ №%d" % card["id"],)).fetchall():
            if sale_id not in ids:
                ids.append(sale_id)
    return ids


def _reversible_in_move(conn, card: dict) -> bool:
    """The sale a move may reverse by itself (the review of 2026-12-02): written in full (no claim [-1] of a record in progress), every live
    line from order_autosale.START on and none in a closed period of «Раздел прибыли». An older sale stays the person's step («Отменить
    продажу»), as before."""
    from . import order_autosale
    if -1 in card["sale_ids"]:
        return False
    ids = [i for i in card["sale_ids"] if i > 0]
    days = [r[0] for r in conn.execute("SELECT day FROM sale WHERE id IN (%s) AND reversed_at IS NULL" % ",".join("?" * len(ids)), ids)] if ids else []
    return all(d >= order_autosale.START and not order_autosale.closed(conn, d) for d in days)


def _reverse_in_move(conn, card: dict, stage: dict, now: str, author: str) -> int:
    """The sale of an order that leaves «Выполнено» / «Отправлен в ТК» for a stage in work or «Отмена» (the owner 2026-12-01): reversed as
    «Отменить продажу» does (reverse_sales: reversed_at, sale_ids emptied, the journal, the audit), in the caller's transaction — a refused
    or lost move rolls the reversal back with it. Back on «Выполнено», order_autosale writes it again."""
    ids = _sale_ids_of(conn, card)
    count = 0
    for sale_id in ids:
        if conn.execute("UPDATE sale SET reversed_at = ?, reversed_by = ? WHERE id = ? AND reversed_at IS NULL", (now, author, sale_id)).rowcount:
            count += 1
            conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "sale_reversed", json.dumps({"id": sale_id})))
    conn.execute("UPDATE order_card SET sale_ids = '[]', updated_at = ? WHERE id = ?", (now, card["id"]))
    add_event(conn, card["id"], now, author, "sale", "Продажа сторнирована: %d поз. (заказ ушёл с «%s» на «%s»)" % (count, card["stage"]["name"], stage["name"]))
    return count


def closed_sale_text(conn, card: dict, today: str) -> Optional[str]:
    """The refusal of the reversal of the order's sale when a live line of it lies in a closed period of «Раздел прибыли» (the audit
    2026-12-04: the closed report, the act, the Dashboard and the ДДС never part); None — every line is open."""
    ids = _sale_ids_of(conn, card)
    days = sorted({r[0] for r in conn.execute("SELECT day FROM sale WHERE id IN (%s) AND reversed_at IS NULL" % ",".join("?" * len(ids)), ids)}) \
        if ids else []
    for day in days:
        text = sales_store._closed_text(conn, day, "сторно продажи", today, "Продажа остаётся в закрытом периоде; возврат денег или "
                                        "шин оформите корректировкой следующего периода («Раздел прибыли» → «Корректировка»).")
        if text:
            return text
    return None


def reverse_sales(conn, card_id, now: str, author: str) -> int:
    """«Отменить продажу» of the order: every live sale line reversed. A line in a closed period refuses it all (OrderError)."""
    card = get_card(conn, card_id)
    closed = closed_sale_text(conn, card, now[:10])
    if closed:
        raise OrderError(closed)
    count = 0
    ids = [i for i in card["sale_ids"] if i > 0]
    if -1 in card["sale_ids"]:                         # a record that never finished: the sales written before the crash are found by their note
        for (sale_id,) in conn.execute("SELECT id FROM sale WHERE note = ? AND source = 'order' AND reversed_at IS NULL", ("Заказ №%d" % card_id,)).fetchall():
            if sale_id not in ids:
                ids.append(sale_id)
    for sale_id in ids:
        try:
            sales_store.reverse_sale(conn, sale_id, now, author, from_order=True)
            count += 1
        except ValueError:
            pass                                  # already reversed by hand
    if card["sale_ids"]:
        conn.execute("UPDATE order_card SET sale_ids = '[]', updated_at = ? WHERE id = ?", (now, card_id))
        add_event(conn, card_id, now, author, "sale", "Продажа сторнирована: %d поз." % count)
        conn.commit()
    return count


def open_order_conflict(conn, phone, point_id=None, besides: Optional[int] = None) -> Optional[dict]:
    """The open order a new order of this phone for `point_id` (None: no point) may not stand beside (the owner 2026-10-27): one of the same
    point or of no point; for an order of no point, any. Our own numbers and dummies (clients.usable) are no client: nothing. Reading only."""
    from . import clients
    if not clients.usable(clients.normalize(phone), clients.own_phones(conn)):
        return None
    return open_card_by_phone(conn, phone, besides, point_id)


def open_card_by_phone(conn, phone, besides: Optional[int] = None, point_id=None) -> Optional[dict]:
    """The newest open order (its stage is of kind «open») of this client phone, or None: {"id", "created_at", "point_id"}. The phone is
    compared the way the feed writes it (connections.normalize_phone), however the card has it typed; a phone that is no phone matches nothing.
    `besides`: an order not to count (the one being made); `point_id`: only orders of that point or of no point. Reading only."""
    from . import connections
    wanted = connections.normalize_phone(phone)
    if not wanted:
        return None
    for card_id, created_at, card_point, card_phone in conn.execute(
            "SELECT c.id, c.created_at, c.point_id, c.client_phone FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
            "WHERE s.kind = 'open' AND c.client_phone != '' AND c.id != ? ORDER BY c.id DESC", (besides or 0,)):
        if connections.normalize_phone(card_phone) == wanted and (not point_id or not card_point or int(card_point) == int(point_id)):
            return {"id": card_id, "created_at": created_at, "point_id": card_point}
    return None
