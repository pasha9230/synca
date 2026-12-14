"""The owner's Google table of orders, sheet «Заказы» (`docs/DECISIONS.md`, 2026-10-23): the panel fills it by itself.

A row is a position of an order. An order joins the table when it is placed (the button «Оформить в WebMIM» or the move to «Заказ
оформлен» or later) while the table is switched on in «Подключения → Google-таблица»: the orders placed before never do. It stays only
while its stage is «Заказ оформлен» or later (`listed`, the owner 2026-11-02): moved back, its rows stay, filled grey; placed again, the fill goes. Its rows are
written once with every column, then only the columns that follow the order (UPDATED) are kept up to date; the owner's own columns and
rows are never touched. The table is written by a web app of Apps Script in the table itself (`docs/integrations/google-sheet-apps-script.md`):
it finds a row by the value «tires:<order>:<position>» in its hidden column «tires_id» (the script adds and hides it; a value moves with
its row when the sheet is sorted; the notes of «Дата счета» and «Дата» held it before 2026-11-01 — the script moves those marks over and
drops the notes: the owner wants no note of a mark), not by a cell the owner may edit, and writes into it only while its «Артикул» and «Телефон» are still what the panel wrote (CHECK).
«Имя» and «Телефон» follow the order since 24.11 (CLIENT): a change in the panel is written over the cell, an unchanged one leaves the cell alone.

Nothing waits for Google in a request: `enroll` only queues the order (`sheet_order`) in the transaction of the move, `flush` sends what
changed since the last answer, after the request in a thread of its own (panel) and every hour (`orders-tick`). A failure is retried later
(RETRY_MINUTES) and said once in the order's journal; a second sender never takes an order that is being sent (`claim_until`), and the script
never makes a second row with the same mark."""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Tuple

from . import connections, order_engine as engine, order_merge, order_report, orders, oth_sale, store, users

KIND = "gsheet"
SHEET = "Заказы"
COLUMNS = ("Дата счета", "№ заказа MIM", "Перемещение MIM", "Артикул", "Наименование", "Кол-во", "Цена MIM", "Сумма MIM",
           "Цена продажи", "Сумма продажи", "Имя", "Телефон", "ПВЗ", "Этап", "Реализация", "Списание", "Прибыль %", "Прибыль ₽",
           "Уведомление точке", "Уведомление клиенту", "Аккаунт", "Условие ₽", "ЕЖ ₽", "Примечание")
OWNERS = ("Примечание",)                    # never filled (the owner 2026-10-30): «Примечание» is the people's; «Дата» is gone (2026-11-01)
NOTE_FLAG = "_oth_sold"                     # an order whose tyres were sold from «На ОТХ» (part D): «N шт продали с ОТХ, осталось M шт» (the owner
                                            # 28.11, over the comment of 13.11) is APPENDED to «Примечание» (oth_note_ops), never written over it
OPTIONAL = ("Аккаунт", "Условие ₽", "ЕЖ ₽")  # the owner 2026-11-02 (the two parts of the terms: 2026-12-01): sent apart («extra»), written only where the sheet has the column; a sheet
                                            # without it (or a script before 2026-11-02, which never reads «extra») takes the rest all the same.
                                            # Not written once: when the value changes (changes) a written row follows it, over a correction in the cell
                                            # (the owner 2026-11-10: the responsible changed — the written rows are theirs; here the panel wins)
SENT = tuple(c for c in COLUMNS if c not in OWNERS + OPTIONAL)  # what a new row is written with (a sheet without «Примечание» still takes it)
ASKED = tuple(c for c in COLUMNS if c != "Примечание" and c not in OPTIONAL)   # what «Проверить» needs; never «tires_id» (the script's KEY_COLUMN:
                                                               # it adds the hidden column by itself, the panel never sends nor reads it)
CLIENT = ("Имя", "Телефон")                                  # the owner 24.11 (ТЗ №88): changed in the panel, they follow the order in every
                                                             # row of it, over a correction in the cell (as «Аккаунт»); not changed — the cell stays
UPDATED = ("№ заказа MIM", "Перемещение MIM", "Дата счета", "Этап", "Реализация", "Списание", "Прибыль %", "Прибыль ₽",
           "Уведомление точке", "Уведомление клиенту") + CLIENT + ("Артикул",)   # the rest is written once; «Артикул» changes only by
                                                                                 # the panel (the owner 28.11): it follows, checked by the old one
FOLLOWED = ("Кол-во", "Сумма MIM", "Сумма продажи")              # a position that gave tyres from «На ОТХ» (oth_sale): its row goes down
CHECK = ("Артикул", "Телефон")                              # the script finds the row by its mark and checks it is still there;
                                                             # the phone too (the lead's review 2026-11-01): two rows of one code swapped
                                                             # by a sort that left their marks behind are «missing», never written over.
                                                             # Always the values the panel wrote last: a new phone is checked by the old one
RECENT_DAYS = 45                                               # the hourly look: the orders placed so recently (and every failing one)
URL = re.compile(r"^https://script\.google\.com/(?:macros|a/macros/[a-z0-9.-]{1,100})/s/[A-Za-z0-9_-]{10,200}/exec$")   # a/macros/<domain>: Workspace
REDIRECT = "https://script.googleusercontent.com/"            # Google answers a web app with a redirect there; anywhere else is refused
RETRY_MINUTES = (5, 5, 5, 5, 5, 10)                            # the owner 2026-11-23: every 5–10 minutes, then every 10 (the minutely chats-sync sends them)
CLAIM_MINUTES = 3
BATCH = 20                                                     # orders sent by one flush after a request (the hourly one takes all)
MINUTE_BATCH = 3                                               # the minutely retries (chats-sync): a hung Google holds the chats no longer (review 2026-11-23)
AUTHOR = "Google-таблица"
REALIZED, FROM_STOCK = "Р", "Б"                                 # the legend of «Реализация» (docs/integrations/google-sheet-columns.md)
NOT_BOUGHT, CANCELLED = "Н", "О"                                # the owner 2026-11-26: «Невыкуп» (the tyres came), «Отмена» (before)
REFUSED = NOT_BOUGHT                                            # the client refused the tyres at the point (before 2026-11-26 the row had «О»)

log = logging.getLogger("tires_sync.sheet")
Transport = Callable[[str, str, Dict[str, str], Optional[bytes]], Tuple[int, Dict[str, str], bytes]]


class SheetError(Exception):
    """The table did not take the rows: the text goes to the journal and the check of «Подключения» (never a secret)."""


# ---- settings -----------------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    """url, enabled, since; secret_for: the address the secret was typed for (the secret never goes to another one); keep_from: «Вести
    заказы, оформленные с» (YYYY-MM-DD, the owner 2026-11-01: «старые не надо»; '' — every queued order, as before)."""
    return dict({"url": "", "enabled": False, "since": "", "secret_for": "", "keep_from": ""}, **connections.get_config(conn, KIND, 0))


DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_day(value) -> str:
    """«Вести заказы, оформленные с»: a day YYYY-MM-DD or empty (every queued order)."""
    value = str(value or "").strip()
    if value and (not DAY.match(value) or not _valid_day(value)):
        raise SheetError("«Вести заказы, оформленные с»: дата вида 01.11.2026.")
    return value


def _valid_day(value: str) -> bool:
    try:
        datetime.strptime(value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def enabled(conn) -> bool:
    s = settings(conn)
    return bool(s["enabled"] and s["url"])


def check_url(url: str, on: bool) -> str:
    url = (url or "").strip()
    if url and not URL.match(url):
        raise SheetError("Адрес веб-приложения: вида https://script.google.com/macros/s/…/exec (скопируйте его из «Развертывания» Apps Script).")
    if on and not url:
        raise SheetError("Чтобы включить, впишите адрес веб-приложения.")
    return url


def save_settings(conn, url: str, on: bool, now: str, author: str, secret_typed: bool = False, keep_from: Optional[str] = None) -> None:
    """The address of the web app and the switch; `since` is the moment it was switched on (the orders placed from then on).
    `secret_typed`: the secret was typed with this address (it is the address's secret from now on). `keep_from` (None: as it was):
    the orders queued before that day are left alone — never sent nor marked (the owner 2026-11-01); «Включено с» is not touched."""
    url = check_url(url, on)
    before = settings(conn)
    keep_from = before["keep_from"] if keep_from is None else check_day(keep_from)
    since = before["since"] if before["enabled"] and on else (now if on else "")
    connections.set_config(conn, KIND, 0, {"url": url, "enabled": bool(on), "since": since,
                                           "secret_for": url if secret_typed else before["secret_for"], "keep_from": keep_from}, now, author)
    if keep_from != before["keep_from"]:
        store.write_audit(conn, now, author, "sheet_keep_from", {"from": before["keep_from"], "to": keep_from})
    conn.commit()


def _kept(conn) -> Tuple[str, list]:
    """The SQL of «Вести заказы, оформленные с» on sheet_order `s` (empty: every order)."""
    day = settings(conn)["keep_from"]
    return (" AND s.placed_at >= ?", [day]) if day else ("", [])


def _secret(conn, box, s: dict) -> Optional[str]:
    """The secret, only for the address it was typed for."""
    if not s["url"] or s["url"] != s["secret_for"]:
        return None
    return connections.get_secret(conn, box, KIND, 0, "secret")


# ---- the queue ----------------------------------------------------------------------------------------------------------------------

LISTED_CODES = orders.PLACED_CODES + ("cancel", "refused", "return", orders.RETURN_AGREE, orders.RETURN_GIVEN)   # «Заказ оформлен» and the system stages after it
BEFORE_CODES = ("new", "talk", "wait", orders.FROM_POINT[0])                                  # before placing, wherever the owner puts them


def listed(conn, card_id: int) -> bool:
    """The order belongs in the table now (the owner 2026-11-02): its stage is «Заказ оформлен» or after it — a system stage by its code
    (moving a stage in the pipeline turns no row grey, the review of 2026-11-02), an own stage of the owner by its place after «Заказ
    оформлен» (orders._needs_placed decides so too). An order back on an earlier stage keeps its rows, filled grey (send_order), and loses
    the fill when it is placed again. A pipeline without «Заказ оформлен»: every own stage."""
    row = conn.execute("SELECT s.code, s.position, s.id, s.pipeline_id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (int(card_id),)).fetchone()
    if row is None:
        return False
    code, position, stage_id, pipeline_id = row
    if code in LISTED_CODES or code in BEFORE_CODES:
        return code in LISTED_CODES
    placed = orders._placed_stage(conn, {"pipeline_id": pipeline_id})              # of the order's own funnel (2026-12-01)
    return placed is None or (position, stage_id) >= (placed["position"], placed["id"])          # the order of list_stages


def enroll(conn, card_id: int, now: str) -> None:
    """The order is placed: it joins the table if the table is on and the order stands on «Заказ оформлен» or later (listed: the button
    «Оформить в WebMIM» whose move of the stage failed puts nothing in). In the caller's transaction; once (a second placing keeps the first)."""
    from . import oth_storage
    if enabled(conn) and listed(conn, card_id) and not oth_storage.is_record(conn, card_id):    # a record of storage: its client's row (13.11)
        conn.execute("INSERT OR IGNORE INTO sheet_order (order_id, placed_at) VALUES (?, ?)", (int(card_id), now))


OPEN_STAGES = ("placed", "moving", "at_point", "oth", "return_agree", "return_given")      # «Заказ оформлен» … «На ОТХ», «На возврат»: not closed


def open_unlisted(conn) -> List[dict]:
    """The open orders (OPEN_STAGES) the table does not have: placed before it was switched on (the owner 2026-10-30). Oldest first."""
    rows = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (%s) AND c.id NOT IN "
                        "(SELECT order_id FROM sheet_order) ORDER BY c.id" % ",".join("?" * len(OPEN_STAGES)), OPEN_STAGES).fetchall()
    return [orders.get_card(conn, r[0]) for r in rows]


def enroll_open(conn, now: str) -> List[int]:
    """`python -m tires_sync sheet-enroll --open`: the open orders placed before the table was on join its queue (the next send writes
    their rows; a row only ever added, the owner's cells never touched). Nothing when the table is off. Returns the orders put in."""
    if not enabled(conn):
        raise SheetError("Google-таблица выключена: включите её в «Подключения → Google-таблица».")
    found = [c["id"] for c in open_unlisted(conn)]
    for card_id in found:
        enroll(conn, card_id, now)
    conn.commit()
    return found


def _due(conn, now: str, full: bool, limit: Optional[int] = None) -> List[int]:
    """The orders to look at: those that failed and wait no longer, never sent, or with a record in the journal since the last look;
    `full` (the hourly tick) looks at every order placed in the last RECENT_DAYS (a WebMIM date read by the snapshot leaves no record) and
    at every failing one: an old closed order is not counted again every hour."""
    if full:
        changed, args = " AND (s.failing > 0 OR s.placed_at >= ?)", [(datetime.fromisoformat(now) - timedelta(days=RECENT_DAYS)).isoformat(timespec="seconds")]
    else:
        changed, args = (" AND (s.failing > 0 OR s.sent_at = '' OR EXISTS (SELECT 1 FROM order_event e WHERE e.order_id = s.order_id"
                         " AND e.id > s.seen_event AND e.author != ?))"), [AUTHOR]             # its own records are no change of the order
    kept, day = _kept(conn)                                                # the orders before «Вести заказы, оформленные с»: never looked at
    if not full:                                                        # the owner 13.11: a client's row follows its record of storage
        changed = changed[:-1] + (" OR EXISTS (SELECT 1 FROM app_state a JOIN order_event e ON e.order_id = CAST(a.value AS INTEGER)"
                                  " WHERE a.key = 'oth_stored:' || s.order_id AND e.id > s.seen_event AND e.author != ?))")
        args = args + [AUTHOR]
    rows = conn.execute("SELECT s.order_id FROM sheet_order s JOIN order_card c ON c.id = s.order_id WHERE (s.next_at = '' OR s.next_at <= ?)"
                        " AND (s.claim_until = '' OR s.claim_until < ?)" + changed + kept +
                        " AND s.order_id NOT IN (SELECT CAST(substr(key, 13) AS INTEGER) FROM app_state WHERE key LIKE 'oth_storage:%')"
                        " ORDER BY s.order_id LIMIT ?", [now, now] + args + day + [limit if limit else (-1 if full else BATCH)])
    return [r[0] for r in rows]


def _claim(conn, card_id: int, now: str) -> bool:
    until = (datetime.fromisoformat(now) + timedelta(minutes=CLAIM_MINUTES)).isoformat(timespec="seconds")
    cur = conn.execute("UPDATE sheet_order SET claim_until = ? WHERE order_id = ? AND (claim_until = '' OR claim_until < ?)", (until, card_id, now))
    conn.commit()
    return cur.rowcount == 1


# ---- the rows of an order -----------------------------------------------------------------------------------------------------------

def _day(text: str) -> str:
    return str(text or "")[:10]


def _stamp(text: str) -> str:
    """«2026-10-23T14:05:00» → «23.10.2026 14:05» (the owner 2026-10-23)."""
    try:
        return datetime.fromisoformat(str(text)).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return ""


def realization(card: dict, conn=None, came: Optional[bool] = None) -> str:
    """«Реализация» of the row. The owner 2026-11-26: «Н» — «Невыкуп», the tyres came to the point and the client refused (on «На ОТХ»; a
    «Отмена» after the tyres came, point_arrival.got_tyres); «О» — «Отмена» before the tyres came. Without `conn` a «Отмена» stays empty
    (as before); a source closed by a merge is no cancel: empty. «Вернули поставщику», «На возврат»: empty, as before. `came`: the caller
    knows the tyres came (the row of a client's order whose tyres went to a record of storage: the record is no arrival of its own)."""
    code = card["stage"].get("code")
    if code in ("done", "shipped"):                  # «Отправлен»: an order to another city handed to the courier (the owner 2026-11-02)
        return FROM_STOCK if card["deal_kind"] == "stock" else REALIZED
    if code == "oth":
        return NOT_BOUGHT
    if code == "cancel" and conn is not None:
        merged = conn.execute("SELECT 1 FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? "
                              "AND m.undone_at = '' AND s.ref = 0", (int(card["id"]),)).fetchone()
        if not merged:                               # «отказ клиента»: «Н» whether the tyres came or not (the owner 2026-11-28)
            return NOT_BOUGHT if came or orders.client_refused(card.get("cancel_reason")) or tyres_came(conn, int(card["id"])) else CANCELLED
    return ""


def tyres_came(conn, order_id: int) -> bool:
    """The owner 2026-11-28: «Н» and «О» go by the fact the tyres came, not by the reason: an arrival (point_arrival.got_tyres) or the
    mark «точка не передала статус» (the tyres came, the point did not press «На точке»). One rule for the table and «Неблагонадёжный»."""
    from . import point_arrival
    return point_arrival.got_tyres(conn, int(order_id)) or point_arrival.marked_no_status(conn, int(order_id))


def _invoice_day(conn, card: dict) -> str:
    """«Дата счета»: the day the order was made in WebMIM (the owner 2026-10-23) — from the snapshot of WebMIM, else the moment the button made it."""
    made = conn.execute("SELECT server, webmim_id, updated_at FROM webmim_create WHERE order_id = ? AND state = 'done'", (card["id"],)).fetchone()
    server = made[0] if made else order_report.WEBMIM_SERVER
    ids = [v for v in (card["webmim_id"], made[1] if made else "") if v]
    found = None
    if ids:
        found = conn.execute("SELECT create_date FROM webmim_order WHERE server = ? AND id IN (%s) AND create_date != '' LIMIT 1"
                             % ",".join("?" * len(ids)), [server] + ids).fetchone()
    if found is None and card["webmim_number"]:
        found = conn.execute("SELECT create_date FROM webmim_order WHERE server = ? AND number = ? AND create_date != '' LIMIT 1",
                             (server, card["webmim_number"])).fetchone()
    if found:
        return _day(found[0])
    return _day(made[2]) if made else ""


def _sent(conn, card_id: int) -> Dict[str, str]:
    """The last message of the order sent to the point («manager») and to the client: when (the task done, by the panel or by hand)."""
    out: Dict[str, str] = {}
    for t in engine.list_tasks(conn, card_id, ("done",)):
        whom = engine.audience(conn, t)
        if whom and t["done_at"] and t["done_at"] > out.get(whom, ""):
            out[whom] = t["done_at"]
    return out


TERMS_PART, OWN_PART = "Условие ₽", "ЕЖ ₽"              # the owner 2026-12-01: the two parts of the supplier's money, each a column of its own


def _profits(conn, card: dict, sold: bool) -> Dict[int, Tuple[float, float, float, float]]:
    """Position → (profit ₽, profit %, «Условие ₽», «ЕЖ ₽») by «Условия расчёта» (the owner 2026-12-01): the sale less the purchase at WebMIM's
    price, plus the supplier's money the terms bring for it — the condition (calc_terms «Условия поставщика %») and ЕЖ («ЁЖ %») of the
    purchase: profit = (Сумма продажи − Сумма MIM) + Сумма MIM × (условие % + ЕЖ %) / 100. The owner sells below the supplier's price on
    purpose: the bonus comes after the marking codes of the done orders are written off. No payment to the point is taken off (the owner:
    the manual count of the table). Profit % = the margin: the profit over the sale. Only an order sold (`sold`: «Р»/«Б»); a position with
    no purchase or no term in force: none (never a made-up 0). A discount brand (calc_terms.counted, the owner 2026-12-03: its discount is
    inside «Цена MIM» already): the condition is not added and «Условие ₽» is 0 — profit = (Сумма продажи − Сумма MIM) + ЕЖ."""
    if not sold:
        return {}
    from . import calc_terms
    terms, day, pricing = calc_terms.list_terms(conn), calc_terms.order_day(conn, card), calc_terms.pricing_of(conn)
    out = {}
    for item in card["items"]:                       # the one count of the expected profit (calc_terms.position_profit)
        try:                                         # the unit prices to the kopeck, as the table always counted them (written rows keep their sums)
            item = dict(item, supplier_price=round(float(item.get("supplier_price") or 0), 2), sale_unit=round(float(item.get("sale_unit") or 0), 2))
        except (TypeError, ValueError):
            continue
        one = calc_terms.position_profit(item, terms, day, pricing)
        if one is None:
            continue
        sale = one["sale"] or 0.0
        profit = round(sale - one["purchase"] + one["bonus"] + one["ezh"], 2)
        out[item["id"]] = (profit, round(profit * 100.0 / sale, 1) if sale else 0.0, one["bonus"], one["ezh"])
    return out


def key(card_id: int, item_id: int) -> str:
    return "tires:%d:%d" % (int(card_id), int(item_id))


def extra_key(card_id: int, item_id: int) -> str:
    """The row of the pieces added to a position after the order had its own number (order_webmim «extra»): its second order of WebMIM."""
    return "tires:%d:%d:2" % (int(card_id), int(item_id))


def day_of_number(conn, number: str) -> str:
    """«Дата счета» of an order of WebMIM known only by its number (typed for a row): the snapshot of WebMIM, else empty."""
    if not number:
        return ""
    found = conn.execute("SELECT create_date FROM webmim_order WHERE server = ? AND number = ? AND create_date != '' LIMIT 1",
                         (order_report.WEBMIM_SERVER, number)).fetchone()
    return _day(found[0]) if found else ""


def sheet_phone(phone) -> str:
    """The phone as the table keeps it (the owner 2026-10-30): 8 and ten digits, no spaces nor +7 — 89111280606."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 11 and digits[0] in "78":
        return "8" + digits[1:]
    return "8" + digits if len(digits) == 10 else digits


def rows_of(conn, card_id: int, placed_at: str, with_note: bool = False) -> Dict[str, dict]:
    """The rows of the order now, as they go to the table: mark → {column of SENT: value}. Numbers are numbers, days are «YYYY-MM-DD» (the
    script makes them dates); the phone is sheet_phone. «Список» of the panel shows card_rows (the comment, the panel's phone)."""
    card = orders.get_card(conn, card_id)
    phone, account = sheet_phone(card["client_phone"]), account_label(conn, card)
    return {mark: dict({c: row[c] for c in SENT}, **{"Телефон": phone, "Аккаунт": account, TERMS_PART: row[TERMS_PART], OWN_PART: row[OWN_PART]},
                       **({NOTE_FLAG: True, "Примечание": row[OTH_NOTE]} if row.get(NOTE_FLAG) else {}),      # the note of a sale from OTH (28.11)
                       **({"_note": row.get("Примечание") or ""} if with_note else {}))      # «Примечание» of the panel (resync)
            for mark, row in card_rows(conn, card, placed_at, _sent(conn, card_id)).items()}


def account_label(conn, card: dict) -> str:
    """«Аккаунт»: the label of the order's responsible, as the card shows it (the owner 2026-11-05: they differ, the responsible wins); else
    (the owner 2026-11-02) «Подпись в таблице заказов» of the order's Avito account — the account of its first chat, else of its first call.
    No account, or an account without the label: empty. Only the table has it: the list of «Заказы» and a point never do."""
    signed = users.get_sheet_label(conn, card["responsible"])
    if signed:
        return signed
    row = (conn.execute("SELECT account_id FROM avito_chat WHERE order_id = ? ORDER BY id LIMIT 1", (card["id"],)).fetchone()
           or conn.execute("SELECT account_id FROM avito_call WHERE order_id = ? ORDER BY call_at, id LIMIT 1", (card["id"],)).fetchone())
    return connections.get_sheet_label(conn, row[0]) if row and row[0] is not None else ""


def card_rows(conn, card: dict, placed_at: str, sent: Optional[Dict[str, str]] = None) -> Dict[str, dict]:
    """rows_of of a card already read; the list of «Заказы» (orders_list) shows the same values. `sent` None: the columns of the
    notifications are empty (not looked up)."""
    card_id = card["id"]
    common = common_of(conn, card, placed_at, sent)
    profits = _profits(conn, card, common["Реализация"] in (REALIZED, FROM_STOCK))     # sold: «Р»/«Б» (the owner 2026-12-01)
    from_oth = oth_sale.from_number(conn, card_id)                 # the positions taken from «На ОТХ»: «Б», the WebMIM order they came from
    merged = order_merge.items_of(conn, card_id)                   # a merge (the owner 2026-10-30); its links are in the panel's history only
    from . import order_webmim
    added = order_webmim.extras(conn, card)                        # pieces added after the order had its own number: a row of their own (2026-11-07)
    out = {}
    from . import calc_terms
    from .supplier_sale import is_hand, purchase_of                # «Цена MIM» of a supplier's sale: the sale price (the owner 2026-12-10)
    pricing = calc_terms.pricing_of(conn)
    day = calc_terms.order_day(conn, card) if getattr(pricing, "sales", None) else ""
    for item in card["items"]:
        qty, buy, sell = int(item["qty"]), round(purchase_of(pricing, item.get("goods_id"), day, float(item["supplier_price"]), is_hand(item))[0], 2),             round(float(item["sale_unit"]), 2)
        profit = profits.get(item["id"])
        row = common
        extra = added.get(item["id"])
        if extra:
            whole, qty = qty, qty - extra["qty"]                     # the first part keeps its pieces; the profit is shared by the pieces
            share = (lambda value, n: round(value * n / whole, 2)) if whole else (lambda value, n: 0.0)    # no pieces: no profit in either
            parts = [share(v, extra["qty"]) for v in (profit[0], profit[2], profit[3])] if profit else None
            out[extra_key(card_id, item["id"])] = dict(common, **{
                "№ заказа MIM": extra["webmim_number"], "Перемещение MIM": extra["transfer_number"], "Дата счета": day_of_number(conn, extra["webmim_number"]),
                "Артикул": item["code"] or item["goods_id"], "Наименование": item["name"], "Кол-во": extra["qty"], "Цена MIM": buy,
                "Сумма MIM": round(buy * extra["qty"], 2), "Цена продажи": sell, "Сумма продажи": round(sell * extra["qty"], 2),
                "Прибыль ₽": parts[0] if profit else "", "Прибыль %": profit[1] if profit else "",
                TERMS_PART: parts[1] if profit else "", OWN_PART: parts[2] if profit else "",
                "Примечание": " ".join(("добавлено к заказу. %s" % (common["Примечание"] or "")).split())})
            if profit:                                               # the first row: what the second does not have (the sum is exact)
                profit = ((round(profit[0] - parts[0], 2), profit[1], round(profit[2] - parts[1], 2), round(profit[3] - parts[2], 2))
                          if whole else (0.0, profit[1], 0.0, 0.0))
            if qty < 1 and not extra["in_base"]:                    # a new position: it never had a row of the first order
                continue
        if item["id"] in from_oth:
            row = dict(common, **_oth_values(conn, card, item["id"], from_oth[item["id"]]), **{"Примечание": " ".join(
                ("%s. %s" % (order_webmim.oth_note(conn, item["id"]), common["Примечание"] or "")).split()),
                "Реализация": FROM_STOCK if common["Реализация"] == REALIZED else common["Реализация"]})
        elif item["id"] in merged and merged[item["id"]]["placed"]:  # a placed source: its WebMIM order, transfer and invoice; else the new order's
            came = merged[item["id"]]
            row = dict(common, **{"№ заказа MIM": came["number"], "Перемещение MIM": came["transfer"],
                                  "Дата счета": _invoice_day(conn, orders.get_card(conn, came["from_order"]))})
        out[key(card_id, item["id"])] = dict(row, **{
            "Артикул": item["code"] or item["goods_id"], "Наименование": item["name"], "Кол-во": qty, "Цена MIM": buy,
            "Сумма MIM": round(buy * qty, 2), "Цена продажи": sell, "Сумма продажи": round(sell * qty, 2),
            "Прибыль ₽": profit[0] if profit else "", "Прибыль %": profit[1] if profit else "",
            TERMS_PART: profit[2] if profit else "", OWN_PART: profit[3] if profit else ""})
    return out


def _oth_values(conn, card: dict, item_id: int, number: str, typed=None) -> dict:
    """«№ заказа MIM», «Перемещение MIM», «Дата счета» of a position «с ОТХ» (the owner 2026-11-05): those of the order its tyres were bought by
    (`number`: oth_sale.from_number), never of the order's own order of WebMIM; own stock has none. What a person typed for this very position
    stays (order_webmim.item_numbers; the owner 2026-11-07: the number typed on the order no longer stands for it, `typed` is not read), and a
    number typed brings its own day. A source gone from the base («Удалённые»): what the order has."""
    from . import order_webmim
    mine = order_webmim.item_numbers(conn, card["id"]).get(item_id, {})
    own, own_transfer = mine.get("webmim_number", ""), mine.get("transfer_number", "")
    first = oth_sale.purchase_order(conn, item_id)
    row = conn.execute("SELECT id, webmim_id, webmim_number, transfer_number FROM order_card WHERE id = ?", (first,)).fetchone() if first else None
    if first and row is None and not (own or own_transfer):
        return {"№ заказа MIM": card["webmim_number"] or card["webmim_id"], "Перемещение MIM": card["transfer_number"], "Дата счета": _invoice_day(conn, card)}
    source = dict(zip(("id", "webmim_id", "webmim_number", "transfer_number"), row)) if row else None
    own_day = ""
    if own:                                                          # typed equal to the source's: the source's day; the order's own: its day
        own_day = ((_invoice_day(conn, source) if source else "") if own == number else
                   _invoice_day(conn, card) if own == (card["webmim_number"] or card["webmim_id"]) else day_of_number(conn, own))
    return {"№ заказа MIM": own or number,
            "Перемещение MIM": own_transfer or (source["transfer_number"] if source else ""),
            "Дата счета": own_day if own else (_invoice_day(conn, source) if source else "")}


def mim_parts(conn, card: dict) -> dict:
    """The purchase of WebMIM of an order on «На ОТХ» (the plan of 2026-11-06), as its first row of the table counts them (a position «с ОТХ»: the
    order of purchase, _oth_values): {"number": «№ заказа MIM», "transfer": «Перемещение MIM», "invoice": «Дата счета» as DD.MM.YYYY}, '' when unknown."""
    numbers = oth_sale.from_number(conn, card["id"])
    held = [i for i in card["items"] if i["id"] in numbers and int(i["qty"]) >= 1]
    if held:
        values = _oth_values(conn, card, held[0]["id"], numbers[held[0]["id"]])
    else:
        values = {"№ заказа MIM": card["webmim_number"] or card["webmim_id"], "Перемещение MIM": card["transfer_number"], "Дата счета": _invoice_day(conn, card)}
    day = str(values["Дата счета"] or "")
    return {"number": str(values["№ заказа MIM"] or ""), "transfer": str(values["Перемещение MIM"] or ""),
            "invoice": "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if len(day) == 10 else ""}


def mim_title(conn, card: dict) -> str:
    """The name of an order on «На ОТХ» (the plan of 2026-11-06: a purchase of WebMIM, its client changes): «№ MIM <number> · пер. <transfer> ·
    счёт <day>» (mim_parts), «без № MIM» without a number; never the client's name."""
    m = mim_parts(conn, card)
    parts = ["№ MIM %s" % m["number"] if m["number"] else "без № MIM"]
    if m["transfer"]:
        parts.append("пер. %s" % m["transfer"])
    if m["invoice"]:
        parts.append("счёт %s" % m["invoice"])
    return " · ".join(parts)


def oth_invoice(conn, card: dict) -> List[dict]:
    """«Дата счета» of an order holding tyres «с ОТХ», for its card: [{order: the order of purchase (0: the order's own, a number typed here or the
    source gone), day}], one per order, as its rows say. Own stock without a typed number has no invoice: []. An order that took nothing: []."""
    from . import order_webmim
    numbers = oth_sale.from_number(conn, card["id"])
    typed = order_webmim.item_numbers(conn, card["id"]) if numbers else {}
    out: List[dict] = []
    for item in card["items"]:
        if item["id"] not in numbers or int(item["qty"]) < 1:
            continue
        first = oth_sale.purchase_order(conn, item["id"])
        known = first and conn.execute("SELECT 1 FROM order_card WHERE id = ?", (first,)).fetchone()
        own_number = bool(typed.get(item["id"], {}).get("webmim_number")) and typed[item["id"]]["webmim_number"] != numbers[item["id"]]
        if first or own_number:
            found = {"order": first if known and not own_number else 0,
                     "day": _oth_values(conn, card, item["id"], numbers[item["id"]])["Дата счета"]}
            if found not in out:
                out.append(found)
    return out


OTH_NOTE = "_oth_note"                      # the panel's note of a sale from OTH (the owner 28.11), the row's value: never «Примечание» itself
OTH_NOTE_SENT = "_oth_note_sent"            # `written`: the note the sheet took last (appended after the owner's text, oth_note_ops)
OTH_NOTE_TEXT = "%d шт продали с ОТХ, осталось %d шт"


def oth_sold_note(conn, card_id: int) -> str:
    """The owner 28.11: «N шт продали с ОТХ, осталось M шт» of the client's order whose tyres lay on «На ОТХ» and were taken by other orders
    (sold by the point or by the office): N — the pieces taken (not given back) from the order or its records of storage, M — what still lies
    in its records (or in the order itself, put on «На ОТХ» the old way). "" when nothing was taken. The rest keeps its own count of days."""
    from . import oth_point_sale, oth_storage
    a = int(card_id)
    records = {int(s["record"]) for s in oth_point_sale.sold_of(conn, a) if s.get("record")}
    if oth_storage.record_of(conn, a) is not None:
        records.add(int(oth_storage.record_of(conn, a)))
    sources = sorted({a} | records)
    marks = ",".join("?" * len(sources))
    from . import order_partial
    partial = order_partial.sheet_note(conn, a)                 # «Частичная выдача» (№78, the owner 2026-12-03): the same appended note
    sold = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM order_item_oth WHERE undone_at = '' AND from_order IN (%s)" % marks, sources).fetchone()[0]
    if not sold:
        return partial
    holders = sorted(records) or [a]
    left = conn.execute("SELECT COALESCE(SUM(qty), 0) FROM order_item WHERE qty > 0 AND order_id IN (%s)" % ",".join("?" * len(holders)),
                        holders).fetchone()[0]
    return "; ".join(t for t in (partial, OTH_NOTE_TEXT % (int(sold), int(left or 0))) if t)


def common_of(conn, card: dict, placed_at: str, sent: Optional[Dict[str, str]] = None) -> dict:
    """The columns of a row that are the order's, not the position's (card_rows)."""
    sent = sent or {}
    from . import oth_point_sale
    sales = bool(oth_point_sale.sold_of(conn, card["id"]))     # the point sold tyres of its record (ТЗ part D, 2026-11-12)
    sold = sales and oth_point_sale.all_sold(conn, card["id"])  # the owner 13.11: «Выполнено» / «О» once every tyre is sold, not for a part
    text = oth_sold_note(conn, card["id"])                      # the owner 28.11: appended to «Примечание», never written over it
    note = {NOTE_FLAG: True, OTH_NOTE: text} if text else {}
    from . import oth_storage
    kept = oth_storage.record_of(conn, card["id"])              # the owner 13.11: one row, the stage of the tyres — the client's row follows
    tyres = card                                                # the record of storage its tyres went to (the record has no row of its own)
    if kept is not None and not sold:
        try:
            tyres = orders.get_card(conn, kept)
        except orders.OrderError:
            tyres = card
    return dict(note, **{"№ заказа MIM": card["webmim_number"] or card["webmim_id"], "Перемещение MIM": card["transfer_number"],
            "Дата счета": _invoice_day(conn, card), "Имя": card["client_name"], "Телефон": connections.format_phone(card["client_phone"]),
            "ПВЗ": card["point"]["name"] if card["point"] else "", "Этап": orders.stage_name(conn, "done") if sold else tyres["stage"]["name"],
            "Реализация": REFUSED if sold else realization(tyres, conn, came=True if kept is not None else None),   # a record: they came
            "Списание": bool(card["codes_written_off_at"]), "Уведомление точке": _stamp(sent.get("manager", "")),
            "Уведомление клиенту": _stamp(sent.get("client", "")), "Примечание": card["comment"]})


def followed(conn, card_id: int) -> set:
    """The rows of the order whose quantity follows it: a position that gave tyres from «На ОТХ» or to a merge, or took them by a merge
    (order_merge; the old row stays at 0 pieces, «Примечание» is the owner's, the owner 2026-10-30)."""
    from . import order_webmim
    split = {r[0] for r in conn.execute("SELECT item_id FROM order_mim_extra WHERE order_id = ?", (int(card_id),))}
    try:
        split |= set(order_webmim.extras(conn, orders.get_card(conn, int(card_id))))
    except orders.OrderError:
        pass
    seconds = {extra_key(card_id, i) for i in split} | {key(card_id, i) for i in split}    # a position split in two orders: both rows follow it
    from . import order_partial                                  # «Частичная выдача» (№78): the order's rows follow the pieces given
    return {key(card_id, i) for i in oth_sale.given(conn, card_id) | order_merge.ever(conn, card_id) | order_partial.given_items(conn, card_id)} | seconds


BASELINE_KEY = "sheet_client_baseline"   # app_state: when the first pass after ТЗ №88 took the names and phones of the panel as followed
SEEN_PHONE = "_seen_phone"               # a written row: the panel's phone taken as followed by that pass; «Телефон» stays what the cell has
                                         # (CHECK), so the next change is still checked by it


def client_baseline(conn, now: str) -> int:
    """Once, at the first pass after ТЗ №88 (the review 24.11): a name or phone changed in the panel BEFORE it is never written over the
    cell (the owner may have corrected it by hand) — only a later change follows. Every written row of an order whose journal has no record
    the table has not looked at yet (seen_event: a change made after the deploy waits there and goes as any change) takes the panel's name
    as written and its phone as SEEN_PHONE. Nothing is sent. An order being sent now (claim) is left: its sender has passed here already.
    Returns the orders touched."""
    if store.get_state(conn, BASELINE_KEY):
        return 0
    touched = 0
    for card_id, seen, rows in conn.execute("SELECT order_id, seen_event, rows FROM sheet_order WHERE rows != '' AND rows != '{}'").fetchall():
        if conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND id > ? AND author != ? LIMIT 1", (card_id, seen, AUTHOR)).fetchone():
            continue
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            continue
        name, phone = " ".join(str(card["client_name"] or "").split()), sheet_phone(card["client_phone"])
        if not _take_as_seen(json.loads(rows or "{}"), name, phone) or not _claim(conn, card_id, now):
            continue
        written = json.loads(conn.execute("SELECT rows FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()[0] or "{}")   # after the claim
        _take_as_seen(written, name, phone)
        conn.execute("UPDATE sheet_order SET rows = ?, claim_until = '' WHERE order_id = ?", (json.dumps(written, ensure_ascii=False), card_id))
        conn.commit()
        touched += 1
    store.set_state(conn, BASELINE_KEY, now)
    conn.commit()
    return touched


def _take_as_seen(written: Dict[str, dict], name: str, phone: str) -> bool:
    """client_baseline on the rows of one order (changed in place): True when a row took something."""
    changed = False
    for row in written.values():
        if "Имя" in row and _differs("Имя", row.get("Имя"), name):
            row["Имя"], changed = name, True
        if "Телефон" in row and _differs("Телефон", row.get(SEEN_PHONE, row.get("Телефон")), phone):
            row[SEEN_PHONE], changed = phone, True
    return changed


def _differs(column: str, before, now) -> bool:
    """A column of UPDATED changed since the panel wrote it. «Телефон» by its number (sheet_phone: a row written as «+7 911 …» before
    2026-10-30 is the same number as «8911…»), «Имя» without the spaces around and inside (ТЗ №88): a new form is no change."""
    if column == "Телефон":
        return sheet_phone(before) != sheet_phone(now)
    if column == "Имя":
        return " ".join(str(before or "").split()) != " ".join(str(now or "").split())
    return before != now


PROFIT_CELLS = ("Прибыль ₽", "Прибыль %", "Условие ₽", "ЕЖ ₽")


def _kept_profit(fields: dict, before: Optional[dict]) -> set:
    """The profit cells written that the panel would make empty while the order is still sold («Р»/«Б»): never sent (the owner 28.11 —
    never «value → empty»; the review 2026-12-01: a brand with no term in «Условия расчёта», a purchase of 0). An order no longer sold
    («О»/«Н», back in work) takes its profit away as before."""
    if not before or fields.get("Реализация") not in (REALIZED, FROM_STOCK):
        return set()
    return {c for c in PROFIT_CELLS if c in fields and fields[c] == "" and before.get(c, "") not in ("", None)}


def changes(now_rows: Dict[str, dict], written: Dict[str, dict], follow=(), grey: bool = False) -> List[dict]:
    """What to send: a new position with every column (`create`), a written one with the columns of UPDATED that changed and the cells
    of CHECK as written (the script writes nothing into a row that no longer has them). A row marked `_missing` (rewritten by hand, or
    said «missing» by a script before 2026-11-11) is not sent; one the script finds gone is made again by send_order. `follow`: the rows
    whose quantity follows the order too (FOLLOWED: a position that gave tyres from «На ОТХ» to a new order, the owner 2026-10-29). OPTIONAL
    columns that changed go in «extra» (never an empty one into a new row). `grey`: the order stands before «Заказ оформлен» (listed): its rows are filled grey, and the fill goes when it is placed again (`shade`, the owner
    2026-11-02: the rows are never taken out)."""
    out = []
    for mark, fields in now_rows.items():
        before = written.get(mark)
        extra = {c: fields[c] for c in OPTIONAL if c in fields and fields[c] != (before or {}).get(c, "")}   # never «Примечание» (oth_note_ops)
        kept = _kept_profit(fields, before)
        extra = {c: v for c, v in extra.items() if c not in kept}
        if before is None:
            op = {"key": mark, "create": True, "fields": {c: fields[c] for c in SENT}}
            if grey:
                op["shade"] = True
        elif not before.get("_missing") and not before.get("_removed"):  # a row removed before 2026-11-11 is never made again (the owner)
            base = dict(before, **({"Телефон": before[SEEN_PHONE]} if SEEN_PHONE in before else {}))   # a phone of before 24.11: not sent
            diff = {c: fields[c] for c in UPDATED + (FOLLOWED if mark in follow else ()) if _differs(c, base.get(c), fields[c]) and c not in kept}
            shade = grey != bool(before.get("_grey"))
            if not diff and not extra and not shade:
                continue
            op = {"key": mark, "create": False, "fields": diff, "check": {c: before.get(c, "") for c in CHECK}}
            if shade:
                op["shade"] = grey
        else:
            continue
        out.append(dict(op, extra=extra) if extra else op)
    return out


# ---- the web app --------------------------------------------------------------------------------------------------------------------

def call(http: Transport, url: str, payload: dict) -> dict:
    """POST to the web app; Google answers by a redirect to the result. The answer is the script's JSON or SheetError."""
    if not URL.match(url or ""):
        raise SheetError("Адрес веб-приложения не задан или не похож на адрес Apps Script.")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        status, headers, data = http("POST", url, {"Content-Type": "application/json"}, body)
        if status in (301, 302, 303, 307, 308):
            where = headers.get("location", "")
            if not where.startswith(REDIRECT) or urllib.parse.urlsplit(where).netloc != urllib.parse.urlsplit(REDIRECT).netloc:
                raise SheetError("Google переадресовал не на результат скрипта: проверьте адрес веб-приложения.")
            status, headers, data = http("GET", where, {}, None)
    except OSError as err:
        raise SheetError("Google не ответил (%s): повторим позже." % type(err).__name__) from None
    if status != 200:
        raise SheetError("Google ответил %d: проверьте, что веб-приложение развернуто и доступ — «Все»." % status)
    try:
        answer = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise SheetError("Ответ не от скрипта (страница Google вместо данных): разверните веб-приложение с доступом «Все».") from None
    if not isinstance(answer, dict):
        raise SheetError("Скрипт ответил не так, как ждёт панель: обновите текст скрипта.")
    if not answer.get("ok"):
        raise SheetError("Скрипт отказал: %s" % str(answer.get("error") or "без причины")[:200])
    return answer


def check(conn, box, http: Transport) -> str:
    """«Проверить»: the secret is right, the sheet «Заказы» is there with every column the panel writes."""
    s = settings(conn)
    secret = _secret(conn, box, s)
    if not secret:
        raise SheetError("Секрет не задан для этого адреса: впишите его." if connections.get_secret(conn, box, KIND, 0, "secret") else "Секрет не задан.")
    answer = call(http, s["url"], {"secret": secret, "sheet": SHEET, "ping": True, "columns": list(ASKED + OPTIONAL),
                                     "optional": list(OPTIONAL)})          # a missing optional one never stops the look at the marks
    missing = [str(c) for c in answer.get("missing") or []]
    needed = [c for c in missing if c not in OPTIONAL]
    if needed:
        raise SheetError("На листе «%s» нет колонок: %s." % (SHEET, ", ".join(needed)))
    said = "Таблица отвечает: лист «%s», все колонки на месте." % SHEET
    if missing:                                                            # the owner 2026-11-02: a warning, the rows go all the same
        said = ("Таблица отвечает: лист «%s», нужные колонки на месте. Нет колонки %s: добавьте её в первую строку листа, иначе она не "
                "заполняется (остальное пишется и без неё; строки, отправленные без неё, заполнятся, только когда значение колонки у заказа изменится)."
                % (SHEET, ", ".join("«%s»" % c for c in missing)))
    number = lambda name: answer.get(name) if isinstance(answer.get(name), int) and not isinstance(answer.get(name), bool) else None
    marked, moved, blocked = number("marked"), number("moved"), number("blocked")
    if marked is None or (missing and answer.get("optional") is not True):  # an older script: no word of the marks (or none looked at)
        return said
    said += (" Строк с меткой (скрытая колонка «tires_id»): %d, перенесено сейчас из примечаний: %d, не перенесено: %d."
             % (marked, moved or 0, blocked or 0))
    if answer.get("filter_outside") is True:                               # a sort from that filter would leave the marks behind
        said += (" Фильтр на листе не включает скрытую колонку «tires_id»: удалите фильтр и создайте заново (Данные → Создать фильтр), "
                 "иначе сортировка из фильтра оторвёт метки.")
    if blocked:                                                            # the owner 2026-11-01: no note of a mark, «Дата» goes last
        said += (" У %d строк метка в примечании расходится с колонкой «tires_id»: примечания оставлены, колонку «Дата» пока не удаляйте "
                 "и напишите разработчику." % blocked)
    return said


# ---- rows removed before 2026-11-11 ----------------------------------------------------------------------------------------------
# From 2026-11-07 the panel removed the rows of an order cancelled before its tyres reached the point (the op «remove»). The owner
# 2026-11-11: «Не удаляй строки вообще»: no row is ever removed now; such an order keeps its rows and gets its columns («Этап»: «Отмена»)
# as any other. A row removed back then is marked `_removed` in sheet_order.rows: it is never made again, on «Отмена» or off it (changes).


# ---- sending ------------------------------------------------------------------------------------------------------------------------

def _retry_at(now: str, failing: int) -> str:
    minutes = RETRY_MINUTES[min(failing, len(RETRY_MINUTES)) - 1]
    return (datetime.fromisoformat(now) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def _last_event(conn, card_id: int) -> int:
    """The last record of the order's journal, with the journal of the record of storage its tyres went to (the owner 13.11: its row follows
    it; _due looks at both, so the mark seen covers both — review 13.11: else the order stays due for ever)."""
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_event WHERE order_id = ? OR order_id = "
                        "(SELECT CAST(value AS INTEGER) FROM app_state WHERE key = 'oth_stored:' || ?)", (card_id, card_id)).fetchone()[0]


def _names(items: List[dict], skip=()) -> str:
    seen: List[str] = []
    for op in items:
        for c in list(op["fields"]) + list(op.get("extra") or {}):
            if c not in seen and c not in skip:
                seen.append(c)
    return ", ".join(c for c in COLUMNS if c in seen)


def client_line(kept: List[dict]) -> str:
    """One record per send of the rows whose «Имя» or «Телефон» the table took (ТЗ №88): how many, never the values (the record of the
    change in the order has them). "" when none."""
    rows = [op for op in kept if any(c in op["fields"] for c in CLIENT)]
    if not rows:
        return ""
    name = any("Имя" in op["fields"] for op in rows)
    phone = any("Телефон" in op["fields"] for op in rows)
    what = "имя и телефон обновлены" if name and phone else ("имя обновлено" if name else "телефон обновлён")
    return "Google-таблица: %s (%d стр.)." % (what, len(rows))


def _failed(conn, card_id: int, failing: int, why: str, now: str, seen: int) -> str:
    if not failing:                                                        # once per streak of failures, not at every retry
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", "Ошибка Google-таблицы: %s" % why)
    conn.execute("UPDATE sheet_order SET failing = ?, error = ?, next_at = ?, seen_event = ?, claim_until = '' WHERE order_id = ?",
                 (failing + 1, why[:300], _retry_at(now, failing + 1), seen, card_id))
    conn.commit()
    return "ошибка: %s" % why


GONE, EDITED = "gone", "edited"        # the script from 2026-11-11: the mark is not in the sheet / the row has another code or phone
REMADE = "Строка Google-таблицы пропала — создана заново: %d стр."
EDITED_LINE = ("Строка Google-таблицы изменена вручную (артикул/телефон) — проверьте её; обновления этой строки не идут: %d стр.")


def _status(replies: List[dict], mark: str) -> str:
    return next((str(r.get("status")) for r in replies if str(r.get("key")) == mark), "")


def _recreate(http: Transport, url: str, secret: str, ops: List[dict], replies: List[dict], current: Dict[str, dict], lost: List[str],
              grey: bool) -> Tuple[List[dict], List[dict], str]:
    """The rows the script answered «gone» for (its mark is nowhere in the sheet: deleted by hand or by a failure, the owner 2026-11-11) are
    sent again at once with every column, as a new position (changes). Returns the ops and the answers with those rows put in their place,
    and why the second send failed ("": it went). A failed one leaves them «gone»: not taken, they go again at the next send."""
    if not lost:
        return ops, replies, ""
    again = changes({m: current[m] for m in lost}, {}, grey=grey)
    try:
        answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": again})
    except SheetError as err:
        return ops, replies, str(err)[:200]
    fresh = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    ops = [op for op in ops if op["key"] not in lost] + again
    replies = [r for r in replies if str(r.get("key")) not in lost] + fresh
    return ops, replies, ""


def _recheck_phone(http: Transport, url: str, secret: str, ops: List[dict], replies: List[dict], failed: str) -> Tuple[List[dict], List[dict], str]:
    """A row said «edited» to an update carrying a new «Телефон» (the review 24.11): the cell may hold that new phone already — the script
    wrote it and its answer was lost (a timeout, a rollback of send_order), or the owner typed it before the panel had it. The same op goes
    once more, checked by the new phone (the code as before): «updated» — the row is the order's, its columns are written and taken; «edited»
    again — a row rewritten by hand, as before. A failed second send leaves those rows not taken (an error: they go again later, never
    marked «edited» by a doubt). The script is not changed: it checks what the panel says."""
    again = [dict(op, check=dict(op["check"], **{c: op["fields"][c] for c in CHECK if c in op["fields"]})) for op in ops   # «Артикул» too (28.11)
             if not op["create"] and any(c in op["fields"] for c in CHECK) and _status(replies, op["key"]) == EDITED]
    if not again:
        return ops, replies, failed
    keys = {op["key"] for op in again}
    try:
        answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": again})
        fresh = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    except SheetError as err:
        fresh, failed = [{"key": k, "status": "error", "error": str(err)[:200]} for k in keys], failed or str(err)[:200]
    ops = [op for op in ops if op["key"] not in keys] + again
    replies = [r for r in replies if str(r.get("key")) not in keys] + fresh
    return ops, replies, failed


def oth_note_ops(current: Dict[str, dict], written: Dict[str, dict]) -> List[dict]:
    """The note of a sale from OTH (NOTE_FLAG, the owner 28.11) of the rows written (not missing, removed or gone), when it is not what the sheet took last:
    sent as the script of 28.11 «сверка» does with «note» only (no column, no fill): the owner's text in «Примечание» stays, the panel's
    is put after it (« · »); the panel's earlier note (`note_prev`) is the only part replaced. Never an empty note: a cell is never emptied.
    REPAIR_CHECK: a script before 28.11 writes nothing of it."""
    out = []
    for mark, fields in current.items():
        before, text = written.get(mark), str(fields.get("Примечание") or "").strip() if fields.get(NOTE_FLAG) else ""
        if not text or before is None or before.get("_missing") or before.get("_removed") or before.get("_gone"):
            continue
        if before.get(OTH_NOTE_SENT) == text:
            continue
        out.append({"key": mark, "create": False, "fields": {}, "check": dict(REPAIR_CHECK), "sync": True, "repair": [], "verify": {},
                    "note": text, "note_prev": before.get(OTH_NOTE_SENT, "")})
    return out


def _send_notes(http: Transport, url: str, secret: str, current: Dict[str, dict], written: Dict[str, dict]) -> Tuple[List[str], str]:
    """oth_note_ops sent; `written` takes what the sheet took («synced», or «same»: it is there). (the rows taken, why not: "" — it went)."""
    ops = oth_note_ops(current, written)
    if not ops:
        return [], ""
    try:
        answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": ops})
    except SheetError as err:
        return [], str(err)[:200]
    replies = {str(r.get("key")): r for r in answer.get("results") or [] if isinstance(r, dict)}
    taken = []
    for op in ops:
        reply = replies.get(op["key"]) or {}
        if reply.get("sync") and str(reply.get("status")) in ("synced", "same"):
            written[op["key"]][OTH_NOTE_SENT] = op["note"]
            taken.append(op["key"])
    return taken, ""                                     # a script before 28.11 takes none: never retried for it (no alarm of it)


def send_order(conn, card_id: int, url: str, secret: str, http: Transport, now: str) -> str:
    """Send what changed in one order (claimed by the caller); returns what happened, in words. No row is ever removed (the owner
    2026-11-11): an order on «Отмена» gets its columns as any other; a row removed before that (`_removed`) is never made again."""
    row = conn.execute("SELECT placed_at, rows, failing FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()
    placed_at, written, failing = row[0], json.loads(row[1] or "{}"), row[2]
    seen = _last_event(conn, card_id)                                      # before the rows: a change made while Google answers is looked at again
    current = rows_of(conn, card_id, placed_at)
    ops = changes(current, written, followed(conn, card_id), grey=not listed(conn, card_id))   # back before «Заказ оформлен»: grey
    gone = [m for m in written if m not in current and not written[m].get("_gone") and not written[m].get("_removed")]
    for m in gone:
        written[m]["_gone"] = True
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", "Позиция убрана из заказа: её строку в Google-таблице поправьте вручную.")
    if not ops and not oth_note_ops(current, written):
        conn.execute("UPDATE sheet_order SET rows = ?, seen_event = ?, claim_until = '' WHERE order_id = ?",
                     (json.dumps(written, ensure_ascii=False), seen, card_id))
        conn.commit()
        return "нечего отправлять"
    replies: List[dict] = []
    if ops:
        try:
            answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": ops})
        except SheetError as err:
            return _failed(conn, card_id, failing, str(err), now, seen)
        replies = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    lost_rows = [op["key"] for op in ops if not op["create"] and _status(replies, op["key"]) == GONE]
    ops, replies, failed = _recreate(http, url, secret, ops, replies, current, lost_rows, grey=not listed(conn, card_id))
    ops, replies, failed = _recheck_phone(http, url, secret, ops, replies, failed)
    results ={str(r.get("key")): str(r.get("status")) for r in replies}
    shaded = {str(r.get("key")): r.get("shade") for r in replies}          # the fill the script made (a script before 2026-11-02 says nothing)
    why = next((str(r.get("error"))[:200] for r in replies if r.get("error")), "") or failed
    unshaded = [op for op in ops if "shade" in op and results.get(op["key"]) in ("created", "updated") and shaded.get(op["key"]) is not op["shade"]]
    if unshaded and not why:
        why = "скрипт таблицы не умеет заливать строки: нужно новое развертывание Apps Script"
    made = [op for op in ops if op["create"] and results.get(op["key"]) in ("created", "updated") and op not in unshaded]   # updated: made
    kept = [op for op in ops if not op["create"] and results.get(op["key"]) == "updated" and op not in unshaded]            # by a lost answer
    missing = [op for op in ops if results.get(op["key"]) == "missing"]   # the script before 2026-11-11: gone or edited, it cannot tell
    edited = [op for op in ops if results.get(op["key"]) == EDITED]
    remade = [op for op in made if op["key"] in lost_rows]
    for op in made + kept:
        written[op["key"]] = dict(written.get(op["key"], {}), **op["fields"], **op.get("extra", {}))
        if "Телефон" in op["fields"]:                                       # the cell has the panel's phone now: no baseline of it is left
            written[op["key"]].pop(SEEN_PHONE, None)
        if "shade" in op:
            written[op["key"]]["_grey"] = op["shade"]
        elif op in remade:                                                 # made again white: no fill of the lost row is left
            written[op["key"]].pop("_grey", None)
    for op in missing + edited:
        written[op["key"]] = dict(written.get(op["key"], {}), _missing=True)
    noted, note_failed = _send_notes(http, url, secret, current, written)   # the owner 28.11: appended, after the rows are there
    why = why or note_failed
    lines = []
    if made:
        lines.append("Записано в Google-таблицу: %d стр." % len(made))
    others = _names([op for op in kept if op["fields"] or op.get("extra")], skip=CLIENT)    # the name and phone: a line of their own
    if others:
        lines.append("Google-таблица обновлена: %s." % others)
    if client_line(kept):
        lines.append(client_line(kept))
    greyed = [op for op in made + kept if op.get("shade") is True]
    cleared = [op for op in kept if op.get("shade") is False]
    if greyed:
        lines.append("Заказ на этапе до «Заказ оформлен»: строки Google-таблицы залиты серым: %d стр." % len(greyed))
    if cleared:
        lines.append("Заказ снова оформлен: серая заливка строк Google-таблицы снята: %d стр." % len(cleared))
    if missing:
        lines.append("Строка Google-таблицы изменена или удалена вручную (другой артикул или строки нет): %d стр. "
                     "Заново не создаём, обновления этих строк не идут." % len(missing))
    if remade:
        lines.append(REMADE % len(remade))
    if edited:
        lines.append(EDITED_LINE % len(edited))
    if noted:
        lines.append("Google-таблица: в «Примечание» дописано, сколько шин продали с ОТХ и сколько осталось: %d стр." % len(noted))
    lost = [op for op in ops if op not in made + kept + missing + edited] + ([{"key": "note"}] if note_failed else [])
    if lost and not failing:                                               # the script did not take them: they go again (said once)
        lines.append("Google-таблица не приняла %d стр.%s: отправим ещё раз." % (len(lost), " (%s)" % why if why else ""))
    for line in lines:
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", line)
    conn.execute("UPDATE sheet_order SET rows = ?, sent_at = ?, failing = ?, error = ?, next_at = ?, seen_event = ?, claim_until = '' WHERE order_id = ?",
                 (json.dumps(written, ensure_ascii=False), now, failing + 1 if lost else 0, (why or "строки не приняты") if lost else "",
                  _retry_at(now, failing + 1) if lost else "", seen, card_id))
    conn.commit()
    return " ".join(lines)


# ---- the rows marked «missing» before 2026-11-11 -------------------------------------------------------------------------------------
# A script before 2026-11-11 said «missing» both for a row deleted and for one rewritten by hand: the panel marked them `_missing` and left
# them. `python -m tires_sync sheet-restore-missing` asks the new script about them once, with nothing to write and no creation: «gone»
# makes the row again (as send_order does), «edited» leaves it marked, «updated» (the row is there as written) takes the mark off.

def restore_candidates(conn) -> List[Tuple[int, str]]:
    """(order, mark) of the rows marked `_missing` of the open orders (OPEN_STAGES, «Вести заказы, оформленные с»), the position still in the
    order. Never a row the panel removed (`_removed`) nor a position taken out of the order (`_gone`)."""
    kept, day = _kept(conn)
    found = []
    for card_id, rows in conn.execute("SELECT s.order_id, s.rows FROM sheet_order s JOIN order_card c ON c.id = s.order_id JOIN order_stage st"
                                      " ON st.id = c.stage_id WHERE st.code IN (%s)" % ",".join("?" * len(OPEN_STAGES)) + kept +
                                      " ORDER BY s.order_id", list(OPEN_STAGES) + day).fetchall():
        for mark, row in json.loads(rows or "{}").items():
            if row.get("_missing") and not row.get("_removed") and not row.get("_gone"):
                found.append((card_id, mark))
    return found


def restore_missing(conn, box, http: Transport, now: str, dry_run: bool = False) -> List[dict]:
    """The rows of restore_candidates, order by order: {"order_id", "key", "result"}. `dry_run`: the list only, nothing is sent nor written.
    result: «создана заново», «изменена вручную, оставлена», «на месте, обновления снова идут», «старый скрипт: не различает, оставлена»,
    «ошибка: …», «занят другой отправкой», «проверка не отправлялась»."""
    found = restore_candidates(conn)
    if dry_run:
        return [{"order_id": o, "key": m, "result": "проверка не отправлялась"} for o, m in found]
    s = settings(conn)
    if not (s["enabled"] and s["url"]):
        raise SheetError("Google-таблица выключена или адрес не задан: включите её в «Подключения → Google-таблица».")
    secret = _secret(conn, box, s) if box is not None else None
    if not secret:
        raise SheetError("Секрет Google-таблицы не задан (или ключ не передан): ничего не отправлено.")
    out: List[dict] = []
    for card_id in sorted({o for o, _ in found}):
        marks = [m for o, m in found if o == card_id]
        if not _claim(conn, card_id, now):
            out += [{"order_id": card_id, "key": m, "result": "занят другой отправкой"} for m in marks]
            continue
        out += _restore_order(conn, card_id, marks, s["url"], secret, http, now)
    return out


def _restore_order(conn, card_id: int, marks: List[str], url: str, secret: str, http: Transport, now: str) -> List[dict]:
    row = conn.execute("SELECT placed_at, rows FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()
    placed_at, written = row[0], json.loads(row[1] or "{}")
    current = rows_of(conn, card_id, placed_at)
    marks = [m for m in marks if m in current]
    asked = [{"key": m, "create": False, "fields": {}, "check": {c: written[m].get(c, "") for c in CHECK}} for m in marks]
    release = lambda: (conn.execute("UPDATE sheet_order SET claim_until = '' WHERE order_id = ?", (card_id,)), conn.commit())
    if not asked:
        release()
        return []
    try:
        answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": asked})
    except SheetError as err:
        release()
        return [{"order_id": card_id, "key": m, "result": "ошибка: %s" % err} for m in marks]
    replies = [r for r in answer.get("results") or [] if isinstance(r, dict)]
    grey = not listed(conn, card_id)
    lost = [m for m in marks if _status(replies, m) == GONE]
    ops, replies, failed = _recreate(http, url, secret, asked, replies, current, lost, grey=grey)
    out, remade = [], 0
    for m in marks:
        status = _status(replies, m)
        if m in lost and status in ("created", "updated"):
            op = next(op for op in ops if op["key"] == m)
            written[m] = dict(op["fields"], **op.get("extra", {}))
            if "shade" in op:
                written[m]["_grey"] = op["shade"]
            remade += 1
            said = "создана заново"
        elif status == EDITED:
            said = "изменена вручную, оставлена"
        elif status == "updated":
            written[m].pop("_missing", None)
            said = "на месте, обновления снова идут"
        elif status == "missing":
            said = "старый скрипт: не различает, оставлена"
        else:
            reason = failed or next((str(r.get("error"))[:200] for r in replies if str(r.get("key")) == m and r.get("error")), "") or status or "нет ответа"
            said = "ошибка: %s" % reason
        out.append({"order_id": card_id, "key": m, "result": said})
    if remade:
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", REMADE % remade)
    conn.execute("UPDATE sheet_order SET rows = ?, claim_until = '' WHERE order_id = ?", (json.dumps(written, ensure_ascii=False), card_id))
    conn.commit()
    return out


# ---- rows wiped by hand (the owner 28.11) --------------------------------------------------------------------------------------------
# A row of the sheet cleared by hand keeps only its hidden mark «tires_id»: the script answers «edited» (its «Артикул» and «Телефон» are not
# what the panel wrote) and the panel stops following it (`_missing`). `python -m tires_sync sheet-repair-blank` (and the owner's button in
# «Подключения → Google-таблица») asks the script of 28.11 about every row written of the orders followed («Вести заказы, оформленные с»):
# a row whose BLANK cells are all empty is written again with the panel's data, as a new position (every column but «Примечание»: never
# written by the repair, the owner's), its fill as the order's (grey before «Заказ оформлен», none after). A row with something else in it
# (corrected by hand) is never written over: it is only listed. A row whose mark is nowhere (its hidden cell cleared too, or deleted) of an
# open order (OPEN_STAGES) is made again at the end of the sheet, as «gone» in send_order; of a closed one it is only listed.
# A script before 28.11 knows nothing of «repair»: each row goes with a check on a column no sheet has (REPAIR_CHECK), so the old script
# answers «edited» or «gone» and writes nothing; the panel sees no «repair» in its answers and says a new deployment is needed.

BLANK = ("Артикул", "Телефон", "Наименование", "Кол-во")
REPAIR_CHECK = {"tires_repair": "28.11"}                     # no sheet has this column: an old script never writes such a row
REPAIR_CHUNK = 50                                            # rows per call: one call holds the script's lock for one pass over the sheet
REPAIRED = "Строка Google-таблицы была стёрта вручную — данные заказа записаны заново: %d стр."
OLD_SCRIPT = ("Скрипт таблицы не умеет искать пустые строки: нужно новое развертывание Apps Script (текст от 28.11). "
              "Ничего не записано.")
SHOWN = ("Артикул", "Наименование", "Кол-во", "Имя", "Телефон", "№ заказа MIM", "Этап")
PARTIAL = "_repair_partial"                                  # a row repaired without some column (the script said why): the values of
                                                             # those columns are not kept as written, so the next send (an UPDATED one)
                                                             # and the next repair (any one, by a plain update) write them; taken off then


def _lacking(why: str) -> List[str]:
    """The columns of «нет колонок: A, B (остальное записано)»."""
    m = re.match(r"нет колонок:\s*(.*?)(?:\s*\(|$)", why or "")
    return [c.strip() for c in m.group(1).split(",") if c.strip()] if m else []


def repair_candidates(conn) -> List[dict]:
    """The rows written of every order followed (any stage, «Вести заказы, оформленные с»; never a record of storage — its client's row
    is the one), the position still in the order: {"order_id", "key", "op", "verify", "open", "partial", "note"}. `op`: what a new row
    would get (changes) without «Примечание», `shade` the order's fill; `verify`: the cells of CHECK as the panel wrote them; `open`: the
    order is on OPEN_STAGES; `partial`: why an earlier repair wrote it without some column; `note`: the panel's «Примечание» of a sale
    from OTH (NOTE_FLAG), never written by the repair. Never a row the panel removed (`_removed`) nor a position taken out (`_gone`)."""
    kept, day = _kept(conn)
    found = []
    for card_id, placed_at, rows, code in conn.execute(
            "SELECT s.order_id, s.placed_at, s.rows, st.code FROM sheet_order s JOIN order_card c ON c.id = s.order_id"
            " JOIN order_stage st ON st.id = c.stage_id WHERE s.order_id NOT IN (SELECT CAST(substr(key, 13) AS INTEGER) FROM app_state"
            " WHERE key LIKE 'oth_storage:%')" + kept + " ORDER BY s.order_id", day).fetchall():
        written = json.loads(rows or "{}")
        marks = [m for m, row in written.items() if not row.get("_removed") and not row.get("_gone")]
        if not marks:
            continue
        try:
            current = rows_of(conn, card_id, placed_at, with_note=True)
            grey = not listed(conn, card_id)
        except Exception:                                                  # one broken order never stops the others (as flush)
            log.exception("the Google table: the rows of order %s", card_id)
            continue
        for m in marks:
            if m in current:
                op = changes({m: current[m]}, {}, grey=grey)[0]
                extra = {c: v for c, v in (op.get("extra") or {}).items() if c != "Примечание"}
                op = dict({k: v for k, v in op.items() if k not in ("extra", "shade")}, shade=grey, **({"extra": extra} if extra else {}))
                found.append({"order_id": card_id, "key": m, "op": op, "verify": {c: written[m].get(c, "") for c in CHECK},
                              "placed_at": placed_at or "", "written": written[m], "panel_note": str(current[m].get("_note") or ""),
                              "open": code in OPEN_STAGES, "partial": str(written[m].get(PARTIAL) or ""),
                              "note": current[m].get("Примечание") if current[m].get(NOTE_FLAG) else None})
    return found


def _filled(values: dict) -> dict:
    """The values worth writing into a row cleared by hand (the safe rules of the resync): no empty one, no «Списание» taken off."""
    return {k: v for k, v in values.items() if v not in ("", None) and not (k == "Списание" and v is not True)}


def _repair_op(c: dict, probe: bool) -> dict:
    """A row asked about (`probe`) or written again in place (only the values that are not empty, «Списание» never taken off): its fill
    set and taken off as the order's (`shade`, as a send does)."""
    op = c["op"]
    out = {"key": c["key"], "create": False, "fields": {} if probe else _filled(op["fields"]), "check": dict(REPAIR_CHECK), "repair": list(BLANK),
           "verify": c["verify"]}
    if probe:
        out["probe"] = True
    else:
        out.update({k: op[k] for k in ("shade",) if k in op})
        if _filled(op.get("extra") or {}):
            out["extra"] = _filled(op["extra"])
    return out


def _create_op(c: dict) -> dict:
    """A row with no mark: a new row (changes), «Примечание» never written; grey only for an order before «Заказ оформлен»."""
    op = {k: v for k, v in c["op"].items() if k != "shade"}
    return dict(op, create=True, **({"shade": True} if c["op"]["shade"] else {}))


def _ask(http: Transport, url: str, secret: str, ops: List[dict], echo: str = "repair", size: int = 0) -> Dict[str, dict]:
    """The script's answers, by mark, chunk by chunk: a chunk that failed answers «error» for its own rows only, the others stand.
    `echo`: the word of the script of 28.11 in every answer («repair», «sync»); none — a script before it: SheetError(OLD_SCRIPT)."""
    out: Dict[str, dict] = {}
    size = size or REPAIR_CHUNK
    for i in range(0, len(ops), size):
        part = ops[i:i + size]
        try:
            answer = call(http, url, {"secret": secret, "sheet": SHEET, "rows": part})
        except SheetError as err:
            out.update({op["key"]: {"status": "error", "error": str(err)[:200]} for op in part})
            continue
        for r in answer.get("results") or []:
            if isinstance(r, dict):
                if echo and r.get(echo) is not True and r.get("status") != "error":      # an error of one row is its own
                    raise SheetError(OLD_SCRIPT)
                out[str(r.get("key"))] = r
    return out


def what_goes(op: dict) -> str:
    """The values to be written, in a line: the columns a person knows the row by, then how many more."""
    values = dict(op["fields"], **op.get("extra", {}))
    shown = ["%s: %s" % (c, values[c]) for c in SHOWN if values.get(c) not in ("", None)]
    rest = sum(1 for c, v in values.items() if c not in SHOWN and v not in ("", None, False))
    return "; ".join(shown) + (" (+%d кол.)" % rest if rest else "")


def _line(c: dict, result: str, reply: Optional[dict] = None, values: str = "") -> dict:
    row = (reply or {}).get("row")
    return {"order_id": c["order_id"], "key": c["key"], "result": result, "values": values, "section": "fix",
            "sheet_row": row if isinstance(row, int) and not isinstance(row, bool) else None}


EDITED_SAID = "правлена вручную (другой артикул/телефон) — не трогаем"
GONE_SAID = "метки на листе нет — будет создана заново в конце листа (пустую строку без метки удалите вручную)"
GONE_CLOSED = "метки на листе нет, заказ закрыт — не создаём"
REMADE_SAID = "метки на листе не было — создана заново в конце листа"
PARTIAL_SAID = "записана не полностью (%s): добавьте колонку на лист, затем проверьте строку"


def repair_blank(conn, box, http: Transport, now: str, author: str = "cli", dry_run: bool = False) -> List[dict]:
    """The rows wiped by hand (see above), order by order: {"order_id", "key", "result", "values", "sheet_row"} (`sheet_row`: the row of
    the sheet, as the script finds it now; None when the mark is nowhere). A row the script finds as written is not listed (unless an
    earlier repair wrote it without some column). A row with no mark at all (wiped with its hidden cell too, or deleted) cannot be found
    by it: of an open order it is made again at the end of the sheet as send_order does with «gone» (the owner 2026-11-11), and the blank
    row left without a mark is the owner's to delete; of a closed order it is only listed. `dry_run`: the script is only asked (nothing
    written there) and nothing is written in the base. `now`: Moscow time (the order's journal). A script before 28.11:
    SheetError(OLD_SCRIPT), nothing written."""
    s = settings(conn)
    if not (s["enabled"] and s["url"]):
        raise SheetError("Google-таблица выключена или адрес не задан: включите её в «Подключения → Google-таблица».")
    secret = _secret(conn, box, s) if box is not None else None
    if not secret:
        raise SheetError("Секрет Google-таблицы не задан (или ключ не передан): ничего не отправлено.")
    found = repair_candidates(conn)
    if not found:
        return []
    probed = _ask(http, s["url"], secret, [_repair_op(c, True) for c in found])
    out: List[dict] = []
    blank, gone, finish = [], [], []
    for c in found:
        reply = probed.get(c["key"]) or {}
        status = str(reply.get("status") or "нет ответа")
        if status == "blank":
            blank.append(c)
        elif status == GONE:
            if c["open"]:
                gone.append(c)
            else:
                out.append(_line(c, GONE_CLOSED))
        elif status == EDITED:
            out.append(_line(c, EDITED_SAID, reply))
        elif status == "filled":
            if c["partial"]:
                (finish.append(c) if not dry_run else out.append(_line(c, PARTIAL_SAID % c["partial"], reply)))
        else:
            out.append(_line(c, "ошибка: %s" % str(reply.get("error") or status)[:200], reply))
    if dry_run:
        return ([_line(c, "пустая — будет записано", probed.get(c["key"]), what_goes(c["op"])) for c in blank]
                + [_line(c, GONE_SAID, None, what_goes(c["op"])) for c in gone] + out)
    claimed = [o for o in sorted({c["order_id"] for c in blank + gone + finish}) if _claim(conn, o, now)]
    out += [_line(c, "занят другой отправкой") for c in blank + gone + finish if c["order_id"] not in claimed]
    until = (datetime.fromisoformat(now) + timedelta(minutes=CLAIM_MINUTES)).isoformat(timespec="seconds")
    try:
        return _repair_write(conn, http, s["url"], secret, now, author, claimed, blank, gone, finish) + out
    finally:                                                               # whatever happened, no order stays claimed by us
        for card_id in claimed:
            conn.execute("UPDATE sheet_order SET claim_until = '' WHERE order_id = ? AND claim_until = ?", (card_id, until))
        conn.commit()


def _repair_write(conn, http: Transport, url: str, secret: str, now: str, author: str, claimed: List[int], blank: List[dict],
                  gone: List[dict], finish: List[dict]) -> List[dict]:
    """repair_blank past the look: the blank rows written in place, the rows without a mark made again, the rows written earlier without
    some column finished by a plain update of those columns (checked by CHECK as written). The script is known to be of 28.11 here."""
    going, making = [c for c in blank if c["order_id"] in claimed], [c for c in gone if c["order_id"] in claimed]
    ending = [c for c in finish if c["order_id"] in claimed]
    answers = _ask(http, url, secret, [_repair_op(c, False) for c in going], echo="") if going else {}
    if making:
        answers.update(_ask(http, url, secret, [_create_op(c) for c in making], echo=""))
    if ending:
        values = lambda c: dict(c["op"]["fields"], **c["op"].get("extra", {}))
        answers.update(_ask(http, url, secret, [{"key": c["key"], "create": False, "check": c["verify"], "fields":
                                                {k: values(c)[k] for k in _lacking(c["partial"]) if k in values(c)}} for c in ending], echo=""))
    done: List[dict] = []
    for card_id in claimed:
        written = json.loads(conn.execute("SELECT rows FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()[0] or "{}")
        fixed = remade = 0
        for c in [c for c in ending if c["order_id"] == card_id]:
            reply = answers.get(c["key"]) or {}
            status, why = str(reply.get("status") or "нет ответа"), str(reply.get("error") or "")[:200]
            if status == "updated":
                written[c["key"]].update({k: v for k, v in dict(c["op"]["fields"], **c["op"].get("extra", {})).items() if k in _lacking(c["partial"])})
                written[c["key"]].pop(PARTIAL, None)
                done.append(_line(c, "дописана: %s" % ", ".join(_lacking(c["partial"])), reply))
            elif status == "error" and why.startswith("нет колонок"):
                done.append(_line(c, PARTIAL_SAID % why, reply))
            else:
                done.append(_line(c, "ошибка: %s" % (why or status), reply))
        for c in [c for c in going + making if c["order_id"] == card_id]:
            reply = answers.get(c["key"]) or {}
            status = str(reply.get("status") or "нет ответа")
            new = c in making
            why = str(reply.get("error") or "")[:200]
            partial = status == "error" and why.startswith("нет колонок")      # the rest is written (the script of 23.11): taken, listed
            if status in (("created", "updated") if new else ("repaired",)) or partial:
                op = _create_op(c) if new else c["op"]
                written[c["key"]] = dict(op["fields"], **op.get("extra", {}))
                if c["note"] is not None:                                   # the panel's note of a sale from OTH: never written, and
                    written[c["key"]]["Примечание"] = c["note"]             # the next send does not take it for a change either
                if op.get("shade"):
                    written[c["key"]]["_grey"] = True
                elif not new:
                    written[c["key"]]["_grey"] = False
                if partial:                                                 # not kept as written: the next send writes them
                    for k in _lacking(why):
                        written[c["key"]].pop(k, None)
                    written[c["key"]][PARTIAL] = why
                remade, fixed = remade + new, fixed + (not new)
                said = PARTIAL_SAID % why if partial else (REMADE_SAID if new else "записана заново")
                done.append(_line(c, said, reply, what_goes(op)))
            elif status in (EDITED, "filled"):                             # typed into between the two calls: left alone
                done.append(_line(c, EDITED_SAID, reply))
            else:
                done.append(_line(c, "ошибка: %s" % (why or status), reply))
        if fixed:
            orders.add_event(conn, card_id, now, AUTHOR, "sheet", REPAIRED % fixed)
        if remade:
            orders.add_event(conn, card_id, now, AUTHOR, "sheet", REMADE % remade)
        conn.execute("UPDATE sheet_order SET rows = ?, claim_until = '' WHERE order_id = ?", (json.dumps(written, ensure_ascii=False), card_id))
        conn.commit()
    repaired = [d for d in done if d["result"] in ("записана заново", REMADE_SAID) or d["result"].startswith("записана не полностью")
                and d["key"] not in {c["key"] for c in ending}]
    if repaired:
        store.write_audit(conn, now, author, "sheet_repair_blank", {"rows": len(repaired), "orders": len({d["order_id"] for d in repaired}),
                                                                    "remade": sum(d["result"] == REMADE_SAID for d in repaired)})
        conn.commit()
    return done

# ---- the sheet set right by the panel (the owner 28.11) ----------------------------------------------------------------------------
# The owner brought back old versions of the sheet: its cells (the stage, «Реализация», …) are not what the panel wrote, and the panel,
# sending only what changed since it wrote (`written`), would never set them right. The owner 28.11: nobody changes the sheet by hand, the
# panel is the truth. `python -m tires_sync sheet-resync` (and «Сверить таблицу с панелью» of the owner) sends every row written of every
# order followed («Вести заказы, оформленные с», any stage) whole: every column the panel writes into a new row (SENT and «Аккаунт»), as
# it would write it now (the profit too: «Условия расчёта», the owner 2026-12-01 — the old rows are counted the same way). The script
# of 28.11 compares each cell and writes the ones that differ (a row cleared by hand is filled again; a row whose «Артикул» or «Телефон»
# is not what the panel wrote too, said apart: the owner 28.11, only the panel changes them). «Примечание»: the owner's text
# stays, the panel's is put after it once (« · »), an empty one gets the panel's; the fill grey before «Заказ оформлен», our grey taken off after.
# THE SAFE RULES (the owner 28.11, after a look at the live sheet): what the look finds is written only where it cannot spoil a cell
# (_plan): never «Примечание» (only the note of a sale from OTH into an empty cell, as the usual send); never a filled cell made empty;
# never «Списание» taken off; «Реализация» only over a code (Р, Б, Н, О) or an empty cell; never a second row («:2») the panel has no
# pieces for any more; never «Дата счета» a day off (said, to be looked at). The rest is listed «не трогаем (решите вручную)» with the
# reason; the panel takes its own values as written for those cells, so the usual send does not write them either. The script stays
# that of 28.11: the panel only sends the cells it may write (the look answers what each cell holds).
# A row whose mark is nowhere: made again at the end of the sheet for an open order; for a closed one only with `closed_too`. After it
# `written` is what the sheet has: the row is followed again (no `_missing`, no baseline of the phone). A script before 28.11 writes
# nothing (REPAIR_CHECK) and the panel says a new deployment is needed.

RESYNCED = "Google-таблица сверена с панелью: исправлено %d стр. (%s)."
EDITED_RESYNC = "артикул/телефон в строке не совпадал с панелью"
KEEP_SAID = "не трогаем (решите вручную)"
NOTE_PANEL = "_note_panel"                                     # what the panel put into «Примечание» after the owner's text (resync)
WRITE_CHUNK = 15                                               # rows written per call: the call has 30 s and the script's lock 30 s
UNSURE = "не подтверждено (%s) — повторите сверку: ничего не потеряно"


def _sync_values(c: dict) -> dict:
    """The row as the panel writes it now (SENT and OPTIONAL; «Примечание» goes apart, as «note»)."""
    values = dict(c["op"]["fields"], **c["op"].get("extra", {}))
    values.pop("Примечание", None)
    return values


def _sync_op(c: dict, probe: bool, go: Optional[dict] = None) -> dict:
    """The look (`probe`: every column, the note of a sale from OTH only) or the writing of the cells `go` of _plan only (the script of
    28.11 writes what it is sent and differs, nothing else; «note» only when «Примечание» is in `go`, the fill only when «заливка» is)."""
    values = _sync_values(c)
    if not probe:
        values = {k: v for k, v in values.items() if k in (go or {})}
    out = {"key": c["key"], "create": False, "fields": {k: v for k, v in values.items() if k in SENT}, "check": dict(REPAIR_CHECK),
           "sync": True, "repair": list(BLANK), "verify": c["verify"], "note_prev": "",
           "note": (c["note"] or "") if probe or "Примечание" in (go or {}) else ""}
    if probe or "заливка" in (go or {}):
        out["shade"] = c["op"]["shade"]
    extra = {k: v for k, v in values.items() if k not in SENT}
    if extra:
        out["extra"] = extra
    if probe:
        out["probe"] = True
    return out


CODES = (REALIZED, FROM_STOCK, NOT_BOUGHT, CANCELLED)


def _as_day(text: str) -> Optional[datetime]:
    """«2026-11-02» or «02.11.2026» (a day typed as text) → the day; else None."""
    text = str(text or "").strip()
    for form, size in (("%Y-%m-%d", 10), ("%d.%m.%Y", 10)):
        try:
            return datetime.strptime(text[:size], form)
        except ValueError:
            continue
    return None


def _days_apart(a: str, b: str) -> Optional[int]:
    one, two = _as_day(a), _as_day(b)
    return abs((one - two).days) if one and two else None


def _blankish(value: str) -> bool:
    """Empty, or a zero (the owner 28.11: a filled number is never written over by 0)."""
    text = str(value if value is not None else "").strip()
    if not text:
        return True
    try:
        return float(text.replace(",", ".")) == 0
    except ValueError:
        return False


def _plan(c: dict, changed: dict) -> Tuple[dict, List[Tuple[str, list, str]]]:
    """The cells the look found different, split by THE SAFE RULES: (to write, [(column, [was, now], why not)])."""
    values = _sync_values(c)
    gone_extra = c["key"].endswith(":2") and str(values.get("Кол-во", "")).strip() in ("", "0", "0.0")
    go: dict = {}
    keep: List[Tuple[str, list, str]] = []
    for k, v in changed.items():
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            continue
        was, now = str(v[0] if v[0] is not None else "").strip(), str(v[1] if v[1] is not None else "").strip()
        if k == "Примечание":                                              # only the note of a sale from OTH, into an empty cell
            if not was and c["note"]:
                go[k] = v
            continue
        if gone_extra:
            if k != "заливка":
                keep.append((k, list(v), "вторая строка заказа: по панели добавленных шин нет"))
            continue
        if k == "заливка":
            go[k] = v
        elif _blankish(now) and not _blankish(was) and k != "Списание":
            keep.append((k, list(v), "в панели пусто, в таблице есть значение" if not now else "в панели 0, в таблице есть число"))
        elif k == "Списание" and was.lower() == "true" and now.lower() != "true":
            keep.append((k, list(v), "в таблице списание отмечено, в панели нет"))
        elif k == "Реализация" and was and was not in CODES:
            keep.append((k, list(v), "в таблице текст, а не код Р/Б/Н/О"))
        elif k == "Дата счета" and was and now and _days_apart(was, now) == 0:
            continue                                                       # the same day typed as text: nothing to write
        elif k == "Дата счета" and was and now and _days_apart(was, now) == 1:
            keep.append((k, list(v), "дата отличается на один день — проверьте"))
        else:
            go[k] = v
    return go, keep


def _keep_line(c: dict, reply: dict, keep: List[Tuple[str, list, str]]) -> dict:
    cut = lambda v: (str(v)[:40] + "…") if len(str(v)) > 40 else str(v)
    line = _line(c, KEEP_SAID, reply, "; ".join("%s: %s → %s (%s)" % (k, cut(v[0]) or "пусто", cut(v[1]) or "пусто", why) for k, v, why in keep))
    line["section"] = "keep"
    return line


def _changes_line(changed: dict) -> str:
    """«Этап: Заказ оформлен → Выполнено; …» (each value cut short)."""
    cut = lambda v: (str(v)[:40] + "…") if len(str(v)) > 40 else str(v)
    return "; ".join("%s: %s → %s" % (k, cut(v[0]) or "пусто", cut(v[1]) or "пусто") for k, v in changed.items()
                     if isinstance(v, (list, tuple)) and len(v) == 2)


def resync(conn, box, http: Transport, now: str, author: str = "cli", dry_run: bool = False, closed_too: bool = False) -> dict:
    """{"rows": [{"order_id", "key", "result", "values", "sheet_row"}], "summary": {…}}: every row that is not as the panel writes it
    (see above), the rows without a mark, the errors; a row as the panel writes it is only counted. `dry_run`: only compared, nothing
    written in the sheet nor in the base. `closed_too`: the rows without a mark of closed orders are made again too. `now`: Moscow time.
    A script before 28.11: SheetError(OLD_SCRIPT), nothing written."""
    s = settings(conn)
    if not (s["enabled"] and s["url"]):
        raise SheetError("Google-таблица выключена или адрес не задан: включите её в «Подключения → Google-таблица».")
    secret = _secret(conn, box, s) if box is not None else None
    if not secret:
        raise SheetError("Секрет Google-таблицы не задан (или ключ не передан): ничего не отправлено.")
    found = repair_candidates(conn)
    summary = {"orders": len({c["order_id"] for c in found}), "rows": len(found), "same": 0, "differs": 0, "blank": 0, "edited": 0,
               "gone_open": 0, "gone_closed": 0, "errors": 0, "fixed": 0, "created": 0, "lacking": [], "fixable": 0, "kept": 0}
    if not found:
        return {"rows": [], "summary": summary}
    probed = _ask(http, s["url"], secret, [_sync_op(c, True) for c in found], echo="sync")
    out: List[dict] = []
    fix, make, settle = [], [], []
    kept: List[dict] = []
    lacking: List[str] = []
    for c in found:
        reply = probed.get(c["key"]) or {}
        status = str(reply.get("status") or "нет ответа")
        lacking += [str(k) for k in reply.get("lacking") or [] if str(k) not in lacking]
        if status == "same":
            summary["same"] += 1
            settle.append(c)
        elif status == "differs":
            summary["differs"] += 1
            summary["blank"] += bool(reply.get("blank"))
            summary["edited"] += bool(reply.get("edited"))
            go, keep = _plan(c, reply.get("changed") or {})
            c["go"], c["keep"] = go, keep
            if keep:
                summary["kept"] += 1
                kept.append(_keep_line(c, reply, keep))
            if go:
                summary["fixable"] += 1
                how = " (стёрта вручную)" if reply.get("blank") else (" (%s)" % EDITED_RESYNC if reply.get("edited") else "")
                out.append(_line(c, ("будет исправлена" if dry_run else "расходится") + how, reply, _changes_line(go)))
                fix.append(c)
            else:
                settle.append(c)                                           # nothing it may write: its cells stay, the panel's taken as written
        elif status == GONE:
            summary["gone_open" if c["open"] else "gone_closed"] += 1
            if c["open"] or closed_too:
                make.append(c)
                out.append(_line(c, GONE_SAID, None, what_goes(c["op"])))
            else:
                out.append(_line(c, "метки на листе нет, заказ закрыт — не создаём (отметьте «создать и их», чтобы создать)", None, what_goes(c["op"])))
        else:
            summary["errors"] += 1
            out.append(_line(c, "ошибка: %s" % str(reply.get("error") or status)[:200], reply))
    summary["lacking"] = lacking
    if dry_run:
        return {"rows": out + kept, "summary": summary}
    rows, busy = _resync_write(conn, http, s["url"], secret, now, fix, make, settle, summary)
    rows += [_line(c, "занят другой отправкой") for c in busy] + [r for r in out if r["result"].startswith(("метки на листе нет, заказ закрыт", "ошибка"))]
    rows += kept
    if summary["fixed"] or summary["created"]:
        store.write_audit(conn, now, author, "sheet_resync", {"orders": summary["orders"], "rows": summary["rows"], "fixed": summary["fixed"],
                                                              "created": summary["created"]})
        conn.commit()
    return {"rows": rows, "summary": summary}


def _taken(c: dict, values: dict, lacking: List[str]) -> dict:
    """The row of `written` once the sheet has the panel's values: what went (never a column the sheet has not: the next send writes it),
    the fill, the note of a sale from OTH as written (never sent)."""
    row = {k: v for k, v in values.items() if k not in lacking}
    for k, v, _ in c.get("keep") or []:                                    # «Артикул»/«Телефон» the panel has not: what the cell has
        if k in CHECK:                                                     # stays the written one (the row is checked and followed by it)
            row[k] = v[0]
    if c["note"] is not None:
        row["Примечание"] = c["note"]
    row["_grey"] = bool(c["op"]["shade"])
    if lacking:
        row[PARTIAL] = "нет колонок: %s" % ", ".join(lacking)
    return row


def _packs(groups: Dict[int, List[dict]], size: int) -> List[List[int]]:
    """The orders in packs of at most `size` rows to write (an order is never split; a bigger one is a pack of its own)."""
    packs: List[List[int]] = []
    n = 0
    for card_id, rows in groups.items():
        if packs and n + len(rows) <= size:
            packs[-1].append(card_id)
            n += len(rows)
        else:
            packs.append([card_id])
            n = len(rows)
    return packs


def _resync_write(conn, http: Transport, url: str, secret: str, now: str, fix: List[dict], make: List[dict], settle: List[dict],
                  summary: dict) -> Tuple[List[dict], List[dict]]:
    """The writing, pack by pack (WRITE_CHUNK rows): each pack's orders are claimed just for it and only our own claim is taken off
    after it (a sender that took one since keeps it). A pack Google did not answer: its rows are not taken (said «не подтверждено»,
    the next look finds them again). Returns the lines and the rows of orders another sender holds."""
    groups: Dict[int, List[dict]] = {}
    for c in fix + make + settle:
        groups.setdefault(c["order_id"], []).append(c)
    writing = {o: [c for c in rows if c in fix or c in make] for o, rows in groups.items()}
    done: List[dict] = []
    busy: List[dict] = []
    for pack in _packs(writing, WRITE_CHUNK):
        until = (datetime.fromisoformat(now) + timedelta(minutes=CLAIM_MINUTES)).isoformat(timespec="seconds")
        mine = [o for o in pack if _claim(conn, o, now)]
        busy += [c for o in pack if o not in mine for c in writing[o]]
        try:
            fixing = [c for o in mine for c in writing[o] if c in fix]
            making = [c for o in mine for c in writing[o] if c in make]
            answers = _ask(http, url, secret, [_sync_op(c, False, c["go"]) for c in fixing], echo="", size=WRITE_CHUNK) if fixing else {}
            if making:
                answers.update(_ask(http, url, secret, [_create_op(c) for c in making], echo="", size=WRITE_CHUNK))
            for card_id in mine:
                done += _resync_take(conn, now, card_id, groups[card_id], fix, make, answers, summary)
        finally:                                                           # only our own claim: a later sender's stays
            for card_id in mine:
                conn.execute("UPDATE sheet_order SET claim_until = '' WHERE order_id = ? AND claim_until = ?", (card_id, until))
            conn.commit()
    return done, busy


def _resync_take(conn, now: str, card_id: int, rows: List[dict], fix: List[dict], make: List[dict], answers: Dict[str, dict],
                 summary: dict) -> List[dict]:
    """One order's answers into `written` and its journal."""
    written = json.loads(conn.execute("SELECT rows FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()[0] or "{}")
    fixed, made, columns, done = 0, 0, [], []
    for c in rows:
        if c not in fix and c not in make:                                 # the sheet has it already: followed again as it is
            written[c["key"]] = _taken(c, _sync_values(c), [])
            continue
        reply = answers.get(c["key"]) or {}
        status = str(reply.get("status") or "нет ответа")
        new = c in make
        why = str(reply.get("error") or "")[:200]
        partial = new and status == "error" and why.startswith("нет колонок")
        if status in ("synced", "same") and not new:
            lack = [str(k) for k in reply.get("lacking") or []]
            written[c["key"]] = _taken(c, _sync_values(c), lack)
            fixed += 1
            columns += [k for k in (reply.get("changed") or {}) if k not in columns]
            done.append(_line(c, "исправлена" + (" (%s)" % EDITED_RESYNC if reply.get("edited") else ""), reply,
                              _changes_line(reply.get("changed") or c.get("go") or {})))
        elif new and (status in ("created", "updated") or partial):
            op = _create_op(c)
            written[c["key"]] = _taken(c, dict(op["fields"], **op.get("extra", {})), _lacking(why) if partial else [])
            made += 1
            done.append(_line(c, REMADE_SAID, reply, what_goes(op)))
        else:
            summary["errors"] += 1
            unsure = status == "error" and why.startswith(("Google не ответил", "Google ответил", "Ответ не от скрипта"))
            done.append(_line(c, UNSURE % why if unsure else "ошибка: %s" % (why or status), reply))
    if fixed:
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", RESYNCED % (fixed, ", ".join(columns) or "заливка"))
    if made:
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", REMADE % made)
    summary["fixed"] += fixed
    summary["created"] += made
    conn.execute("UPDATE sheet_order SET rows = ? WHERE order_id = ?", (json.dumps(written, ensure_ascii=False), card_id))
    conn.commit()
    return done


def summary_line(summary: dict, dry_run: bool) -> str:
    """The totals in words, for the command and the page."""
    said = ("Заказов проверено: %d, строк: %d; как в панели: %d; расходятся: %d (из них стёрты: %d, артикул/телефон не совпадал: %d); "
            "%s: %d; не трогаем (решите вручную): %d; без метки: %d у открытых, %d у закрытых; ошибок: %d." % (
                summary["orders"], summary["rows"], summary["same"], summary["differs"], summary["blank"], summary["edited"],
                "будет исправлено строк" if dry_run else "можно было исправить строк", summary.get("fixable", 0), summary.get("kept", 0),
                summary["gone_open"], summary["gone_closed"], summary["errors"]))
    if not dry_run:
        said += " Исправлено строк: %d, создано заново: %d." % (summary["fixed"], summary["created"])
    if summary["lacking"]:
        said += " На листе нет колонок: %s — добавьте их в первую строку." % ", ".join(summary["lacking"])
    return said


def flush(conn, box, http: Transport, now: str, full: bool = False, limit: Optional[int] = None) -> Dict[int, str]:
    """Send the queued orders whose rows changed (order → what happened). The table off, no address or no secret: nothing goes."""
    s = settings(conn)
    if not (s["enabled"] and s["url"]) or box is None:
        return {}
    secret = _secret(conn, box, s)
    if not secret:
        return {}
    client_baseline(conn, now)                                             # once: the names and phones changed before ТЗ №88 stay
    done: Dict[int, str] = {}
    with order_report.kpi_pass():                                          # the KPI of a month counted once for the pass
        for card_id in _due(conn, now, full, limit):
            if not _claim(conn, card_id, now):
                continue
            try:
                done[card_id] = send_order(conn, card_id, s["url"], secret, http, now)
            except Exception as err:                                       # one broken order never stops the others behind it
                conn.rollback()
                log.exception("the Google table: order %s", card_id)
                row = conn.execute("SELECT failing FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()
                done[card_id] = _failed(conn, card_id, row[0] if row else 0, "сбой панели (%s): сообщите разработчику." % type(err).__name__,
                                        now, _last_event(conn, card_id))
    return done


def status(conn) -> dict:
    """What «Подключения» shows: how many orders are in the table, how many fail now and the last failure."""
    total, failing = conn.execute("SELECT COUNT(*), COALESCE(SUM(failing > 0), 0) FROM sheet_order").fetchone()
    last = conn.execute("SELECT order_id, error FROM sheet_order WHERE failing > 0 ORDER BY order_id DESC LIMIT 1").fetchone()
    return {"orders": total, "failing": failing, "last_error": {"order_id": last[0], "error": last[1]} if last else None}


# ---- a lasting failure --------------------------------------------------------------------------------------------------------------

LASTING_MINUTES = 55               # the owner 2026-11-23: five retries and more, then at 55 minutes «Нужно действие» and a task to the admin
ALERTED_KEY = "sheet_lasting_alerted"
STREAK_STARTS = ("Ошибка Google-таблицы:%", "Google-таблица не приняла%")       # said once, when a streak of failures begins (_failed, send_order)
LASTING_ALERT = "Tires Sync: Google-таблица не принимает заказы дольше %d мин: %s (последняя ошибка: %s). Проверьте «Подключения → Google-таблица»."
RECOVERED = "Tires Sync: Google-таблица снова принимает заказы."


def lasting(conn, now: str) -> List[dict]:
    """The orders whose failures go on for LASTING_MINUTES or longer (the streak begins at its first record in the order's journal)."""
    edge = (datetime.fromisoformat(now[:19]) - timedelta(minutes=LASTING_MINUTES)).isoformat(timespec="seconds")
    found = []
    kept, day = _kept(conn)                                                # an order left alone never keeps the alarm on
    for card_id, error in conn.execute("SELECT s.order_id, s.error FROM sheet_order s WHERE s.failing > 0" + kept + " ORDER BY s.order_id",
                                       day).fetchall():
        row = conn.execute("SELECT MAX(at) FROM order_event WHERE order_id = ? AND author = ? AND kind = 'sheet' AND (text LIKE ? OR text LIKE ?)",
                           (card_id, AUTHOR) + STREAK_STARTS).fetchone()
        if row and row[0] and row[0][:19] <= edge:
            found.append({"order_id": card_id, "since": row[0], "error": error})
    return found


def lasting_alarm(conn, now: str) -> Optional[Tuple[str, bool]]:
    """(text, notice) for the owner, once per episode: the alert when an order has failed for LASTING_MINUTES, the note when none has any more.
    The episode turns only when the caller says it was told (alarm_told). None: nothing new to say. The table switched off: the episode is
    over without a word."""
    alerted = store.get_state(conn, ALERTED_KEY)
    if not enabled(conn):
        if alerted:
            store.set_state(conn, ALERTED_KEY, "")
        return None
    found = lasting(conn, now)
    if found and not alerted:
        names = ", ".join("№%d" % f["order_id"] for f in found[:10]) + (" и ещё %d" % (len(found) - 10) if len(found) > 10 else "")
        return LASTING_ALERT % (LASTING_MINUTES, names, (found[-1]["error"] or "без текста")[:200]), False
    if alerted and not found:
        return RECOVERED, True
    return None


def alarm_told(conn, now: str, notice: bool) -> None:
    """The owner was told what lasting_alarm gave: the episode begins (the alert) or ends (the note). cli._alert said False (Telegram refused
    it): the next hour says it again."""
    store.set_state(conn, ALERTED_KEY, "" if notice else now[:19])


# ---- «Нужно действие» (the owner 2026-11-23: the row must reach the table) ----------------------------------------------------------

ESCALATED_KEY = "sheet_escalated:%d"         # app_state, per order: the start of the streak already escalated (one red record and one task)
NEED_ACTION = ("Нужно действие: заказ не записан в Google-таблицу %d мин (попыток: %d). Ошибка: %s. Проверьте «Подключения → "
               "Google-таблица» и лист «Заказы»; после исправления строка запишется сама.")
TASK_TITLE = "Важное · Google-таблица не приняла заказ №%s: разобраться"


def admin_login(conn) -> str:
    """Whom «Нужно действие» goes to: the owner's login of the alerts (the panel's setting of the alerts; the admin who hears the failures)."""
    from . import order_notify
    return order_notify.get_owner_login(conn)


def escalate(conn, now: str) -> List[int]:
    """Every order whose rows the table has refused for LASTING_MINUTES (lasting): once per streak, a red record «Нужно действие» in its
    journal (the bell shows it) and a task «Важное · …» to the admin with the error and the order's data. A streak over (sent at last):
    its mark goes, so a new streak is told again. Returns the orders told now."""
    from . import order_manager, tasks
    told = []
    if not enabled(conn):                                                  # switched off on purpose: nothing to escalate (review 2026-11-23)
        return told
    failing = {r[0] for r in conn.execute("SELECT order_id FROM sheet_order WHERE failing > 0")}
    for key, in conn.execute("SELECT key FROM app_state WHERE key LIKE 'sheet_escalated:%'").fetchall():
        if int(key.split(":")[1]) not in failing:                      # sent at last: the next streak is a new one
            conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
    for found in lasting(conn, now):
        card_id, since = found["order_id"], found["since"]
        if store.get_state(conn, ESCALATED_KEY % card_id) == since:
            continue
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            continue
        tries = conn.execute("SELECT failing FROM sheet_order WHERE order_id = ?", (card_id,)).fetchone()[0]
        minutes = int((datetime.fromisoformat(now[:19]) - datetime.fromisoformat(since[:19])).total_seconds() // 60)
        error = (found["error"] or "без текста")[:150]
        orders.add_event(conn, card_id, now, AUTHOR, "sheet", NEED_ACTION % (minutes, tries, error), level="red")
        label = order_manager.label(card)
        point = (card.get("point") or {}).get("name") or "точка не указана"
        items = sum(int(i["qty"] or 0) for i in card["items"])
        note = ("Ошибка таблицы: %s. Заказ №%s (панель №%d), этап «%s», %s, позиций %d (%d шт.), клиент %s. Не записан с %s, попыток %d."
                % (error, label, card_id, card["stage"]["name"], point, len(card["items"]), items, card["client_name"] or "без имени",
                   since[11:16], tries))[:tasks.NOTE_MAX]
        try:                                                             # the owner's login of the alerts: a panel user or the main login
            tasks.add(conn, kind="other", title=(TASK_TITLE % label)[:tasks.TITLE_MAX], due_at=now[:16], note=note, now=now, author=AUTHOR,
                      assignee=admin_login(conn), allowed=None, order_id=card_id, commit=False)
        except tasks.TaskError:
            pass                                                         # the red record is there all the same
        store.set_state(conn, ESCALATED_KEY % card_id, since)
        told.append(card_id)
    conn.commit()
    return told
