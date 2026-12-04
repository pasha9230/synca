"""«Канал» of an order (the owner 2026-12-04, step 10 of the map): the channel of sales of «Раздел прибыли» (split_channel: the accounts of
Avito, «Сайт», the own ones) the order counts in. By default it is found as it always was (finance_split._order_labels: a channel whose
«Откуда» is the order's — the orders of «Каталог клиента» go to the channel the owner chose there, none = as before —, else the account of
the order's chat or call); the office may choose it by hand on the card (order_card.sale_channel, 0 = by default). The shares of a channel
and the rules of the money are untouched: the order only says which channel's they are.

And the funnel «B2B» (the same step): the orders of the clients' catalog (shop_cart) go to its first stage instead of «Передано с точки» of
«Воронка 1» (the hand-overs of the points stay there). Made once (store._migrate, when the base has orders of the catalog; or with the
first such order); the funnel deleted by the owner is never made again: the orders of the catalog go to «Передано с точки» as before."""
from __future__ import annotations

import json
import logging
from typing import Dict, Iterable, List, Optional

from . import finance, orders
from .orders import OrderError

log = logging.getLogger(__name__)
NONE = "без канала"
B2B_KEY = "b2b_pipeline"              # app_state: the id of the funnel «B2B» (made once; MAKING or a deleted id: none)
MAKING = "making:"                    # + the moment: a making older than STALE (the process killed meanwhile) is tried again
STALE_MINUTES = 10
B2B_NAME = "B2B"
B2B_NEW = "Новый B2B-заказ"           # the name of its first stage (role «new»; the audit 2026-12-04)
B2B_OFF_BOARD = ("talk", "wait")      # no talk nor waiting list for an order of the catalog: off the board of «B2B» (they stay: a role each)


# ---- the channel --------------------------------------------------------------------------------------------------------------------

def choices(conn) -> List[dict]:
    """The channels a person may choose: every channel of «Раздел прибыли» not hidden, [{"id", "label", "kind"}]."""
    return [{"id": r[0], "label": r[1], "kind": r[2]} for r in
            conn.execute("SELECT id, label, kind FROM split_channel WHERE hidden = 0 ORDER BY position, id")]


def _settings(conn) -> dict:
    from . import finance_split
    return finance_split.settings(conn)


def of_orders(conn, order_ids: Iterable[int]) -> Dict[int, dict]:
    """{order: {"label": the channel ('' — none of the settings), "manual": chosen by hand, "id": the channel's id or None}} — the channel
    «Раздел прибыли», the Dashboard and «Отчёт за период» count the order in (finance_split._order_labels, then account_of)."""
    from . import finance_split
    ids = sorted({int(o) for o in order_ids if o})
    if not ids:
        return {}
    data = _settings(conn)
    by_label = {c["label"]: c["id"] for c in data["channels"]}
    manual = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        manual.update({r[0]: r[1] for r in conn.execute("SELECT id, sale_channel FROM order_card WHERE id IN (%s) AND sale_channel != 0"
                                                       % ",".join("?" * len(part)), part)})
    out = {}
    for oid, label in finance_split._order_labels(conn, ids).items():
        label = finance_split.account_of(data, label) if label else ""
        cid = by_label.get(label)
        # a label no channel of the settings has is never shown: it may be a person's «Подпись в таблице заказов» (the table's only)
        out[oid] = {"label": label if cid is not None else "", "manual": oid in manual and cid == manual[oid], "id": cid}
    return out


def label_of(conn, order_id) -> str:
    return of_orders(conn, [order_id]).get(int(order_id), {}).get("label", "")


def matching(conn, wanted: str) -> set:
    """The orders of the filter «Канал»: `wanted` a channel's id, or "none" — the orders no channel of the settings takes."""
    rows = [r[0] for r in conn.execute("SELECT id FROM order_card")]
    found = of_orders(conn, rows)
    if wanted == "none":
        return {oid for oid, c in found.items() if c["id"] is None}
    try:
        cid = int(wanted)
    except (TypeError, ValueError):
        return set()
    return {oid for oid, c in found.items() if c["id"] == cid}


def _money_days(conn, card: dict) -> List[str]:
    """The days the order's money lies on in «Раздел прибыли»: its sales, and the payment to the point (one a chain: the arrival, the
    day the tyres left, the day of the result — a stage that is not «обычный»)."""
    days = {r[0] for r in conn.execute("SELECT DISTINCT day FROM sale WHERE note = ? AND reversed_at IS NULL", ("Заказ №%d" % card["id"],))}
    got = conn.execute("SELECT arrived_at, left_at FROM order_arrival WHERE order_id = ? AND COALESCE(undone_at, '') = ''", (card["id"],)).fetchone()
    days |= {str(v)[:10] for v in (got or ()) if v}
    if card["stage"].get("kind") != "open" and card.get("entered_at"):
        days.add(str(card["entered_at"])[:10])
    return sorted(d for d in days if d)


def set_channel(conn, order_id, channel_id, now: str, author: str) -> bool:
    """«Канал» chosen by hand (0 / '' — «как определяется сам»). Refused when a sale of the order lies in a closed period: its sums are
    closed (finance.check_open; a correction of a later period fixes it). A line in the order's journal. False: nothing changed."""
    card = orders.get_card(conn, order_id)
    try:
        wanted = int(channel_id or 0)
    except (TypeError, ValueError):
        raise OrderError("Канал: выберите из списка.")
    old = int((conn.execute("SELECT sale_channel FROM order_card WHERE id = ?", (card["id"],)).fetchone() or [0])[0] or 0)
    if old == wanted:
        return False                                  # the same (a hidden channel kept as it is too)
    if wanted:
        row = conn.execute("SELECT label, hidden FROM split_channel WHERE id = ?", (wanted,)).fetchone()
        if row is None or row[1]:
            raise OrderError("Такого канала нет в «Разделе прибыли» (или он скрыт).")
    try:
        finance.check_open(conn, *_money_days(conn, card))
    except finance.FinanceError as err:
        raise OrderError("Канал не меняется: деньги заказа (продажа или выплата точке) в закрытом периоде. " + str(err))
    before = label_of(conn, card["id"]) or NONE
    conn.execute("UPDATE order_card SET sale_channel = ?, updated_at = ? WHERE id = ?", (wanted, now, card["id"]))
    after = label_of(conn, card["id"]) or NONE
    orders.add_event(conn, card["id"], now, author, "channel", "Канал продажи: «%s» → «%s»%s." % (
        before, after, " (выбран вручную)" if wanted else " (определяется сам)"), level="grey")
    conn.commit()
    return True


# ---- the funnel «B2B» ---------------------------------------------------------------------------------------------------------------

def b2b_pipeline(conn) -> Optional[int]:
    """The funnel «B2B» if it is there (never made, or deleted by the owner: None)."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (B2B_KEY,)).fetchone()
    if not row or not str(row[0]).isdigit():
        return None
    found = conn.execute("SELECT id FROM order_pipeline WHERE id = ?", (int(row[0]),)).fetchone()
    return found[0] if found else None


def _stale(since: str, now: str) -> bool:
    from datetime import datetime, timedelta
    try:
        return datetime.fromisoformat(since) < datetime.fromisoformat(now) - timedelta(minutes=STALE_MINUTES)
    except ValueError:
        return True


def ensure_b2b(conn, now: str) -> Optional[int]:
    """The funnel «B2B», made once (the stages of every role as any new funnel, orders.create_pipeline; the first one called «Новый
    B2B-заказ»; talk and the waiting list off its board). A funnel the owner already called «B2B» is taken as it is. Once made, never
    again: deleted by the owner — None (the orders of the catalog go to «Передано с точки» as before)."""
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (B2B_KEY,)).fetchone()
    if row and str(row[0]).startswith(MAKING) and _stale(str(row[0])[len(MAKING):], now):
        conn.execute("DELETE FROM app_state WHERE key = ? AND value = ?", (B2B_KEY, row[0]))
        conn.commit()
    elif row:
        return b2b_pipeline(conn)
    making = MAKING + now
    conn.commit()
    # the key first, as a lock: the panel and a timer starting at once make one funnel (the other one sees MAKING: none for now)
    if conn.execute("INSERT OR IGNORE INTO app_state (key, value) VALUES (?, ?)", (B2B_KEY, making)).rowcount != 1:
        conn.commit()
        return b2b_pipeline(conn)
    conn.commit()
    try:
        have = conn.execute("SELECT id FROM order_pipeline WHERE name = ? COLLATE NOCASE", (B2B_NAME,)).fetchone()
        if have:
            pid = have[0]
        else:
            names = {"new": B2B_NEW} if not conn.execute("SELECT 1 FROM order_stage WHERE name = ? COLLATE NOCASE AND role != 'new'",
                                                           (B2B_NEW,)).fetchone() else {}
            pid = orders.create_pipeline(conn, B2B_NAME, now, names=names)
            conn.execute("UPDATE order_stage SET on_board = 0 WHERE pipeline_id = ? AND role IN (%s)" % ",".join("?" * len(B2B_OFF_BOARD)),
                         (pid,) + B2B_OFF_BOARD)
            conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)",
                         (now, "system", "b2b_pipeline", json.dumps({"id": pid}, ensure_ascii=False)))
        conn.execute("UPDATE app_state SET value = ? WHERE key = ?", (str(pid), B2B_KEY))
        conn.commit()
    except Exception:                                 # not made: the key goes, the next order (or start) tries again
        conn.rollback()
        conn.execute("DELETE FROM app_state WHERE key = ? AND value = ?", (B2B_KEY, making))
        conn.commit()
        raise
    return pid


def shop_stage(conn, now: str) -> dict:
    """The stage a new order of the clients' catalog lands on: the first stage (role «new») of «B2B»; no «B2B» — «Передано с точки» of
    «Воронка 1», as before."""
    try:
        pid = ensure_b2b(conn, now)
    except Exception:                                 # never the client's order lost over the funnel: «Передано с точки» as before
        log.exception("the funnel «B2B» is not made")
        pid = None
    if pid is not None:
        stage = orders.role_stage(conn, "new", pipeline_id=pid)
        if stage is not None and stage["pipeline_id"] == pid:
            return stage
    return orders.ensure_from_point_stage(conn)
