"""«Вопросы точек и бота» removed (the owner 2026-12-25): what once was a line of «Входящие» is a record of the order's feed or a note of
«Журнал». The helpers the tests read them with."""
from __future__ import annotations

import json

from tires_sync import order_manager


def journal_notes(conn):
    """The notes of «Журнал» written instead of a line (audit «alert»/«notice»), newest first."""
    return [json.loads(r[0]).get("text", "") for r in conn.execute("SELECT detail FROM audit WHERE action IN ('alert', 'notice') ORDER BY id DESC")]


def questions(conn):
    """The free questions of the points: [(point, text)], newest first."""
    found = []
    for text in journal_notes(conn):
        if text.startswith("Сообщение точки «") and " в ВК: " in text:
            head, body = text.split(" в ВК: ", 1)
            found.append((head[len("Сообщение точки «"):-1], body))
    return found


def order_notes(conn, card, levels=("red", "yellow")):
    """The records of the order of these colours, newest first."""
    marks = ",".join("?" * len(levels))
    return [r[0] for r in conn.execute("SELECT text FROM order_event WHERE order_id = ? AND level IN (%s) ORDER BY id DESC" % marks,
                                       (card,) + tuple(levels))]


def disputes(conn):
    """Why the commands of the points were doubtful, newest first (the journal of the commands)."""
    return [o[len(order_manager.DISPUTE):] for (o,) in conn.execute(
        "SELECT outcome FROM order_command_log WHERE outcome LIKE ? ORDER BY rowid DESC", (order_manager.DISPUTE + "%",))]


def disputed(conn):
    """The notes of the doubtful commands (the order's yellow record or «Журнал»), newest first."""
    feed = [r[0] for r in conn.execute("SELECT text FROM order_event WHERE text LIKE 'Спорная команда точки%' ORDER BY id DESC")]
    return feed + [t for t in journal_notes(conn) if t.startswith("Спорная команда точки")]


def for_owner(conn):
    """What once waited in «Входящие» for the owner: the doubtful commands still waiting («Журнал» → «Спорные команды точек») and the
    free questions of the points (notes of «Журнал»). The count of the old mgr.new_count()."""
    return len(order_manager.list_disputes(conn)) + len(questions(conn))
