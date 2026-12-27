"""«Финансы → Журнал операций» и «ДДС» (the owner 2026-11-30, ТЗ «Финансы» §3, §4 п.1, 2, 4, 5, 6). The owner and the partner only
(panel/routes_finance_ledger).

The journal is one feed of every movement of money; each row has one source, never two:
- «расход» — a row of «Расходы» (finance_expense): the split (finance_split) counts it as before;
- «приход» on a card of a participant — a row of «Получено на карту» (finance_card_receipt), written there (it fills the order's card);
- «выдано на расходы» — a row of finance_advance: a transfer from a participant's own money to his money given to another one;
- another «приход» (the cash a point got from a client, …) or «перевод» between the wallets (the supplier, a participant, …) — finance_op;
- a payment to a point — «Рассчитан» of «Выплаты точкам» (point_paid): read here, never typed again.

The wallets («кошельки», where the money lies): a participant of the split's settings — his own money («m:<id>») and the money given him
for the expenses («a:<id>»); «наличные у точек» (the cash the points got from the clients); «поставщик» (the deposit, below 0 a debt).
«Не указан» holds the rows of before the wallets (an expense without «откуда», the money on a card of a login no participant has).

«Откуда деньги» of an expense decides who gets it back in the split: his own money — he does; the money given him — its giver does (as
the rest of what he gave); the cash of the points or the supplier — nobody. A row without a wallet is counted as it always was.

The money of the clients and the purchase from the supplier are counted by the panel from the sales of the orders (finance_dds, rows
«auto»). The supplier is no money of the business: «Деньги» (the total) is the other wallets; a payment to the supplier goes out of them.

ДДС of a period: per wallet the balance at the start and at the end (a balance typed by hand on a day is the balance at the start of that
day), what came in and went out, by day / week / month and by article; the payments to the points come from «Выплаты точкам» only (an
expense «Выплата точкам» is the split's accrual and stays out of the ДДС: one record, one source); «наценка ↔ деньги»: the profit of the
split for the period against the change of the money, the difference explained line by line.

A row of a closed period (finance.check_open) is never added, changed nor deleted."""
from __future__ import annotations

import io
import json
import os
import re
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import finance
from .finance import FinanceError, _event, _money, _ru_day, check_amount, check_article, check_comment, check_day

OWN, GIVEN = "m:", "a:"
POINTS, SUPPLIER, NONE = "points", "supplier", "none"
COMMON = "common"                     # «Общая касса»: the business's own cash, no participant's (the owner 2026-12-10)
OUTSIDE = ""                                                         # the world outside the wallets: the clients, the services, the points
KINDS = {"income": "приход", "expense": "расход", "transfer": "перевод"}
RECEIPT_ARTICLE = "Переводы клиентов на карту"
ADVANCE_ARTICLE = "Выдано на расходы"
POINT_PAID_ARTICLE = "Выплаты точкам"
INCOME_ARTICLES = ("Наличные на точке", "Предоплата", "Отправка ТК", "Прочий приход")
TRANSFER_ARTICLES = ("Оплата поставщику", "Оплата поставщику за ОТХ", "Возврат от поставщика", ADVANCE_ARTICLE, "Сдача наличных с точки", "Выплата участнику",
                     "Перевод между участниками")
SETTINGS_KEY = "finance_ledger_settings"
FILE_MAX = 5 * 1024 * 1024
BODY_MAX = FILE_MAX + 512 * 1024                                     # a form with a file of 5 MB
MAX_BULK = 300
CENT = 0.005


class LedgerError(FinanceError):
    """A refused action; the text is for the person."""


def _norm(text) -> str:
    return " ".join(str(text or "").replace("ё", "е").replace("Ё", "Е").lower().split())


# ---- the wallets ------------------------------------------------------------------------------------------------------------------------

def member_of(wallet: str) -> Optional[int]:
    tail = str(wallet or "")[2:]
    return int(tail) if str(wallet or "")[:2] in (OWN, GIVEN) and tail.isdigit() else None


def _members(conn) -> Dict[int, str]:
    from . import finance_split
    return finance_split.member_names(conn)


def wallets(conn, names: Optional[Dict[int, str]] = None) -> List[dict]:
    """The wallets to choose from: each participant's own money and his money given for the expenses, the points' cash, the supplier."""
    names = _members(conn) if names is None else names
    out = []
    for mid, name in names.items():
        out.append({"key": OWN + str(mid), "name": "%s — свои" % name})
        out.append({"key": GIVEN + str(mid), "name": "%s — выданные на расходы" % name})
    out.append({"key": POINTS, "name": "Наличные у точек"})
    out.append({"key": COMMON, "name": "Общая касса"})
    from . import money_cash                  # «Расчётный счёт» (the owner 2026-12-15): a place for the future, off by default
    if money_cash.bank_on(conn):
        out.append({"key": money_cash.BANK, "name": money_cash.BANK_NAME})
    out.append({"key": SUPPLIER, "name": "Поставщик (депозит / долг)"})
    return out


def wallet_label(conn, key: str, names: Optional[Dict[int, str]] = None) -> str:
    if not key:
        return "—"
    if key == NONE:
        return "Не указан"
    if key == POINTS:
        return "Наличные у точек"
    if key == COMMON:
        return "Общая касса"
    if key == "bank":
        return "Расчётный счёт"
    if key == SUPPLIER:
        return "Поставщик (депозит / долг)"
    names = _members(conn) if names is None else names
    who = member_of(key)
    name = names.get(who, "участник №%s (удалён из настроек)" % who)
    return ("%s — свои" if key.startswith(OWN) else "%s — выданные на расходы") % name


def check_wallet(conn, value, spend: bool = False, given: bool = False) -> str:
    """A wallet of the list; `spend`: an expense may be paid from the money given for the expenses; `given`: a transfer may go there."""
    key = str(value or "").strip()
    known = {w["key"] for w in wallets(conn)}
    if key not in known:
        raise LedgerError("Кошелёк: выберите из списка.")
    if key.startswith(GIVEN) and not (spend or given):
        raise LedgerError("«Выданные на расходы» тратятся только на расходы, а пополняются переводом от другого участника.")
    return key


def used_members(conn) -> set:
    """The participants a wallet of a row names (finance_split.used_members: never removed from the settings)."""
    keys = set()
    for sql in ("SELECT wallet FROM finance_expense WHERE deleted_at = '' AND wallet != ''",
                "SELECT wallet_from FROM finance_op WHERE deleted_at = ''", "SELECT wallet_to FROM finance_op WHERE deleted_at = ''",
                "SELECT wallet FROM finance_wallet_open WHERE deleted_at = ''", "SELECT wallet FROM finance_point_paid_wallet"):
        keys |= {r[0] for r in conn.execute(sql)}
    keys.add(settings(conn)["points_wallet"])
    return {member_of(k) for k in keys if member_of(k) is not None}


def settings(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"points_wallet": str(data.get("points_wallet") or POINTS)}


def save_settings(conn, points_wallet, now: str, author: str) -> None:
    """The wallet the payments to the points are paid from unless one payment names its own (set_point_wallet)."""
    key = check_wallet(conn, points_wallet)
    old = settings(conn)["points_wallet"]
    if key != old:
        for p in point_payments(conn, "2100-01-01"):
            if finance.closed_period(conn, p["day"]):
                conn.execute("INSERT OR IGNORE INTO finance_point_paid_wallet (pay_key, wallet, author, at) VALUES (?,?,?,?)",
                             (p["key"], old, author, now))
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (SETTINGS_KEY, json.dumps({"points_wallet": key})))
    _event(conn, now, author, "ledger", 0, "settings", "ДДС: выплаты точкам по умолчанию из кошелька «%s»" % wallet_label(conn, key))


# ---- the receipt of an operation (a file) -----------------------------------------------------------------------------------------------

def _mime(data: bytes) -> Optional[str]:
    head = bytes(data[:12])
    if head[:5] == b"%PDF-":
        return "application/pdf"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if head[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def save_file(conn, filename, data: bytes, now: str, author: str) -> int:
    """A receipt kept in the base (as the act of a return, oth_return_act): a picture (JPEG, PNG, WEBP) or a PDF up to 5 MB."""
    name = os.path.basename(str(filename or "").replace("\\", "/")).strip()[:120] or "чек"
    if not data:
        raise LedgerError("Файл чека пустой.")
    if len(data) > FILE_MAX:
        raise LedgerError("Файл чека больше 5 МБ.")
    mime = _mime(data)
    if mime is None:
        raise LedgerError("Чек: только картинка (JPEG, PNG, WEBP) или PDF.")
    return int(conn.execute("INSERT INTO finance_file (name, mime, size, data, uploaded_at, uploaded_by) VALUES (?,?,?,?,?,?)",
                            (name, mime, len(data), bytes(data), now, author)).lastrowid)


def get_file(conn, file_id) -> Optional[dict]:
    row = conn.execute("SELECT id, name, mime, size, data FROM finance_file WHERE id = ?", (file_id,)).fetchone()
    return dict(zip(("id", "name", "mime", "size", "data"), row[:4] + (bytes(row[4]),))) if row else None


# ---- the articles -----------------------------------------------------------------------------------------------------------------------

def articles(conn) -> Dict[str, List[str]]:
    """By kind: the default articles and every one typed before."""
    own = {k: [r[0] for r in conn.execute("SELECT DISTINCT article FROM finance_op WHERE kind = ? ORDER BY article", (k,))]
           for k in ("income", "transfer")}
    return {"expense": finance.articles(conn), "income": list(dict.fromkeys(list(INCOME_ARTICLES) + own["income"])),
            "transfer": list(dict.fromkeys(list(TRANSFER_ARTICLES) + own["transfer"]))}


# ---- the operations of their own (finance_op): «приход» and «перевод» --------------------------------------------------------------------

OP_FIELDS = ("id", "day", "kind", "amount", "article", "account", "wallet_from", "wallet_to", "order_id", "comment", "file_id", "author",
             "created_at", "updated_at")


def get_op(conn, op_id) -> dict:
    row = conn.execute("SELECT %s FROM finance_op WHERE id = ? AND deleted_at = ''" % ", ".join(OP_FIELDS), (op_id,)).fetchone()
    if row is None:
        raise LedgerError("Такой операции нет (или она удалена).")
    return dict(zip(OP_FIELDS, row))


def _op_text(conn, r: dict) -> str:
    from . import finance_split
    return "%s · %s · %s · %s · %s → %s%s%s%s%s" % (
        r["day"], KINDS[r["kind"]], r["article"], _money(r["amount"]), wallet_label(conn, r["wallet_from"]) if r["wallet_from"] else "извне",
        wallet_label(conn, r["wallet_to"]), (" · " + finance_split.split_label(r["account"])) if r["account"] else "",
        (" · заказ №%d" % r["order_id"]) if r["order_id"] else "", (" · " + r["comment"]) if r["comment"] else "",
        " · чек" if r["file_id"] else "")


def _check_op(conn, row: dict) -> dict:
    from . import finance_split
    kind = row.get("kind")
    if kind not in ("income", "transfer"):
        raise LedgerError("Тип: приход или перевод.")
    out = {"kind": kind, "day": check_day(row.get("day")), "amount": check_amount(row.get("amount")),
           "article": check_article(row.get("article")), "account": finance_split.check_split_to(conn, row.get("account")),
           "order_id": finance.check_order(conn, row.get("order")), "comment": check_comment(row.get("comment")),
           "file_id": int(row["file_id"]) if row.get("file_id") else None}
    if kind == "income":
        if str(row.get("from") or "").strip():
            raise LedgerError("Приход приходит извне: «Откуда» оставьте пустым (для движения между кошельками — «перевод»).")
        out["wallet_from"] = OUTSIDE
        out["wallet_to"] = check_wallet(conn, row.get("to"))
        if out["wallet_to"] == SUPPLIER:
            raise LedgerError("Приход не идёт в «Поставщик»: это не наши деньги. Возврат от поставщика — «перевод» из «Поставщик» в кошелёк.")
    else:
        out["wallet_from"] = check_wallet(conn, row.get("from"))
        out["wallet_to"] = check_wallet(conn, row.get("to"))
        if out["wallet_from"] == out["wallet_to"]:
            raise LedgerError("Перевод: «Откуда» и «Куда» — разные кошельки.")
    return out


@finance.locked
def add_op(conn, row: dict, now: str, author: str) -> int:
    r = _check_op(conn, row)
    finance.check_open(conn, r["day"])
    cur = conn.execute("INSERT INTO finance_op (day, kind, amount, article, account, wallet_from, wallet_to, order_id, comment, file_id, author, "
                       "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (r["day"], r["kind"], r["amount"], r["article"], r["account"], r["wallet_from"], r["wallet_to"], r["order_id"],
                        r["comment"], r["file_id"], author, now, now))
    _event(conn, now, author, "op", cur.lastrowid, "add", "Операция: " + _op_text(conn, r))
    return int(cur.lastrowid)


@finance.locked
def update_op(conn, op_id, row: dict, now: str, author: str) -> bool:
    old = get_op(conn, op_id)
    row = dict(row)
    if "file_id" not in row:
        row["file_id"] = old["file_id"]
    new = _check_op(conn, row)
    if all(old[k] == v for k, v in new.items()):
        return False
    finance.check_open(conn, old["day"], new["day"])
    conn.execute("UPDATE finance_op SET day = ?, kind = ?, amount = ?, article = ?, account = ?, wallet_from = ?, wallet_to = ?, order_id = ?, "
                 "comment = ?, file_id = ?, updated_at = ? WHERE id = ?",
                 (new["day"], new["kind"], new["amount"], new["article"], new["account"], new["wallet_from"], new["wallet_to"],
                  new["order_id"], new["comment"], new["file_id"], now, op_id))
    _event(conn, now, author, "op", op_id, "edit", "Операция изменена: было %s → стало %s" % (_op_text(conn, old), _op_text(conn, new)))
    return True


@finance.locked
def delete_op(conn, op_id, now: str, author: str) -> None:
    old = get_op(conn, op_id)
    finance.check_open(conn, old["day"])
    conn.execute("UPDATE finance_op SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, op_id))
    _event(conn, now, author, "op", op_id, "delete", "Операция удалена: " + _op_text(conn, old))


# ---- one form for every kind: where a row is written ------------------------------------------------------------------------------------

def add(conn, row: dict, now: str, author: str) -> Tuple[str, int]:
    """A row of the journal's form (day, amount, kind, article, from, to, account, order, comment, file_id) goes to its one source:
    an expense to «Расходы», a transfer to «выданные на расходы» to finance_advance, the rest to finance_op. Returns (source, id)."""
    kind = row.get("kind")
    if kind == "expense":
        if str(row.get("to") or "").strip():
            raise LedgerError("Расход уходит из кошелька наружу: «Куда» оставьте пустым (для движения между кошельками — «перевод»).")
        wallet = str(row.get("from") or "").strip()
        if wallet:
            wallet = check_wallet(conn, wallet, spend=True)
        return "expense", finance.add_expense(conn, row.get("day"), row.get("article"), row.get("amount"), row.get("comment"), now, author,
                                              split_to=row.get("account") or "", wallet=wallet, order=row.get("order"),
                                              file_id=row.get("file_id"))
    to = str(row.get("to") or "").strip()
    if kind == "transfer" and str(row.get("from") or "").strip().startswith(GIVEN):
        raise LedgerError("Из «выданных на расходы» деньги уходят только на расходы. Неистраченный остаток возвращается тому, кто дал, "
                          "в разделе прибыли.")
    if kind == "transfer" and to.startswith(GIVEN):
        source = check_wallet(conn, row.get("from"))
        if not source.startswith(OWN):
            raise LedgerError("«Выданные на расходы» пополняются только из своих денег другого участника.")
        if str(row.get("order") or "").strip() or str(row.get("account") or "").strip():
            raise LedgerError("У «выдано на расходы» нет заказа и аккаунта: оставьте их пустыми.")
        check_wallet(conn, to, given=True)
        from . import finance_split
        advance_id = finance_split.add_advance(conn, row.get("day"), member_of(source), member_of(to), row.get("amount"), row.get("comment"),
                                               now, author)
        if row.get("file_id"):
            conn.execute("UPDATE finance_advance SET file_id = ? WHERE id = ?", (int(row["file_id"]), advance_id))
        return "advance", advance_id
    if kind == "income" and to.startswith(GIVEN):
        raise LedgerError("«Выданные на расходы» пополняются только переводом от другого участника.")
    return "op", add_op(conn, row, now, author)


def update(conn, src: str, row_id: int, row: dict, now: str, author: str) -> bool:
    """A row changed from the journal: an expense (finance.update_expense, «Кто платил» of a row of before kept while «Откуда» is
    empty) or an operation; «выдано на расходы», the money on a card and a payment to a point are changed where they are written."""
    if src == "expense":
        if row.get("kind") != "expense":
            raise LedgerError("Расход не превращается в другой тип: удалите его и добавьте новую запись.")
        if str(row.get("to") or "").strip():
            raise LedgerError("Расход уходит из кошелька наружу: «Куда» оставьте пустым.")
        old = finance.get_expense(conn, row_id)
        wallet = str(row.get("from") or "").strip()
        keep_payer = not wallet and not old["wallet"]
        if wallet:
            wallet = check_wallet(conn, wallet, spend=True)
        return finance.update_expense(conn, row_id, row.get("day"), row.get("article"), row.get("amount"), row.get("comment"), now, author,
                                      split_to=row.get("account") or "", wallet=None if keep_payer else wallet, order=row.get("order"),
                                      file_id=row["file_id"] if "file_id" in row else finance.KEEP)
    if src == "op":
        if row.get("kind") == "expense":
            raise LedgerError("Операция не превращается в расход: удалите её и добавьте расход.")
        to = str(row.get("to") or "").strip()
        if to.startswith(GIVEN) or str(row.get("from") or "").strip().startswith(GIVEN):
            raise LedgerError("«Выдано на расходы» добавляется новой записью.")
        return update_op(conn, row_id, row, now, author)
    raise LedgerError("Эта запись меняется там, где она внесена.")


def delete(conn, src: str, row_id: int, now: str, author: str) -> None:
    if src == "expense":
        finance.delete_expense(conn, row_id, now, author)
    elif src == "advance":
        from . import finance_split
        finance_split.delete_advance(conn, row_id, now, author)
    elif src == "op":
        delete_op(conn, row_id, now, author)
    else:
        raise LedgerError("Эта запись удаляется там, где она внесена.")


def history(conn, src: str, row_id: int) -> List[dict]:
    kind = {"expense": "expense", "advance": "advance", "op": "op", "receipt": "receipt"}.get(src)      # «auto», «point»: no history here
    if not kind:
        return []
    return [{"at": r[0], "author": r[1], "action": r[2], "text": r[3]} for r in conn.execute(
        "SELECT at, author, action, text FROM finance_event WHERE kind = ? AND row_id = ? ORDER BY id", (kind, row_id))]


# ---- many rows at once: pasted from a table ---------------------------------------------------------------------------------------------

BULK_COLUMNS = ("Дата", "Сумма", "Тип", "Статья", "Откуда", "Куда", "Аккаунт", "Заказ", "Комментарий")
KIND_WORDS = {"приход": "income", "расход": "expense", "перевод": "transfer"}


def _bulk_day(text: str) -> str:
    text = text.strip()
    found = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})", text)
    if found:
        d, m, y = found.groups()
        text = "%04d-%02d-%02d" % (int(y) + (2000 if len(y) == 2 else 0), int(m), int(d))
    return text


def _bulk_wallet(conn, text: str, names: Dict[int, str]) -> str:
    key = _norm(text)
    if not key or key in ("—", "-", "извне", "наружу"):
        return ""
    for w in wallets(conn, names):
        if key in (_norm(w["key"]), _norm(w["name"])):
            return w["key"]
    if key in ("точки", "наличные у точек", "наличные точек"):
        return POINTS
    if key == "поставщик":
        return SUPPLIER
    for mid, name in names.items():
        if key == _norm(name) or key == _norm(name + " свои"):
            return OWN + str(mid)
        if key in (_norm(name + " выданные"), _norm(name + " выданные на расходы")):
            return GIVEN + str(mid)
    raise LedgerError("кошелёк «%s» не найден" % text.strip())


def _bulk_account(conn, text: str) -> str:
    from . import finance_split
    key = _norm(text)
    if not key or key == "по статье":
        return ""
    if key == "общий":
        return finance_split.SPLIT_COMMON
    if key == "точки":
        return finance_split.SPLIT_POINTS
    data = finance_split.settings(conn)
    label = finance_split.account_of(data, text)
    if label in {a["label"] for a in data["accounts"]}:
        return finance_split.SPLIT_ACCOUNT + label
    raise LedgerError("аккаунт «%s» не найден" % text.strip())


def parse_bulk(conn, text: str) -> List[dict]:
    """The rows pasted from a table (columns BULK_COLUMNS, by a tab or «;»); a header row is skipped. Every row checked before any is
    written: LedgerError names the line."""
    names = _members(conn)
    rows = []
    lines = [l for l in str(text or "").replace("\r", "").split("\n") if l.strip()]
    if len(lines) > MAX_BULK:
        raise LedgerError("За раз не больше %d строк." % MAX_BULK)
    for number, line in enumerate(lines, 1):
        cells = [c.strip() for c in (line.split("\t") if "\t" in line else line.split(";"))]
        cells += [""] * (len(BULK_COLUMNS) - len(cells))
        if number == 1 and _norm(cells[0]) == "дата":
            continue
        try:
            kind = KIND_WORDS.get(_norm(cells[2]))
            if kind is None:
                raise LedgerError("тип: приход, расход или перевод")
            row = {"day": check_day(_bulk_day(cells[0])), "amount": cells[1], "kind": kind, "article": cells[3],
                   "from": _bulk_wallet(conn, cells[4], names), "to": _bulk_wallet(conn, cells[5], names),
                   "account": _bulk_account(conn, cells[6]), "order": cells[7], "comment": "; ".join(c for c in cells[8:] if c)}
            check_amount(row["amount"])
            check_article(row["article"])
        except FinanceError as err:
            raise LedgerError("Строка %d: %s" % (number, str(err).rstrip("."))) from None
        rows.append(row)
    if not rows:
        raise LedgerError("Вставьте строки: %s." % ", ".join(BULK_COLUMNS))
    return rows


def add_bulk(conn, rows: List[dict], now: str, author: str) -> int:
    """All the rows or none (the caller rolls back on LedgerError)."""
    for number, row in enumerate(rows, 1):
        try:
            add(conn, row, now, author)
        except FinanceError as err:
            raise LedgerError("Строка %d: %s Ничего не записано." % (number, err)) from None
    return len(rows)


# ---- the balances typed by hand ---------------------------------------------------------------------------------------------------------

@finance.locked
def add_open(conn, wallet, day, amount, comment, now: str, author: str) -> int:
    from .amounts import parse_amount
    key = check_wallet(conn, wallet, spend=True)
    day = check_day(day)
    try:
        value = round(parse_amount(amount), 2)
    except ValueError:
        raise LedgerError("Остаток: нужно число (со знаком «−», если долг).") from None
    if abs(value) > finance.MAX_AMOUNT:
        raise LedgerError("Остаток: не больше 10 000 000 ₽.")
    comment = check_comment(comment)
    finance.check_open(conn, day)
    cur = conn.execute("INSERT INTO finance_wallet_open (wallet, day, amount, comment, author, created_at) VALUES (?,?,?,?,?,?)",
                       (key, day, value, comment, author, now))
    _event(conn, now, author, "ledger", cur.lastrowid, "open", "Остаток «%s» на начало %s: %s%s" % (
        wallet_label(conn, key), _ru_day(day), ("−" + _money(-value)) if value < 0 else _money(value), (" · " + comment) if comment else ""))
    return int(cur.lastrowid)


@finance.locked
def delete_open(conn, row_id, now: str, author: str) -> None:
    row = conn.execute("SELECT wallet, day, amount FROM finance_wallet_open WHERE id = ? AND deleted_at = ''", (row_id,)).fetchone()
    if row is None:
        raise LedgerError("Такого остатка нет (или он удалён).")
    finance.check_open(conn, row[1])
    conn.execute("UPDATE finance_wallet_open SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, row_id))
    _event(conn, now, author, "ledger", row_id, "open_delete", "Остаток «%s» на %s удалён (%s)" % (
        wallet_label(conn, row[0]), _ru_day(row[1]), _money(row[2])))


def list_open(conn) -> List[dict]:
    return [dict(zip(("id", "wallet", "day", "amount", "comment", "author"), r)) for r in conn.execute(
        "SELECT id, wallet, day, amount, comment, author FROM finance_wallet_open WHERE deleted_at = '' ORDER BY day DESC, id DESC")]


# ---- the payments to the points («Выплаты точкам» → «Рассчитан») --------------------------------------------------------------------------

# «Сняли с кассы» from the cash wallet of ДДС came on 2026-12-15 (the review): a period closed before keeps «points» (the close never moves it)
TILL_CLOSED_BEFORE = "2026-12-16T00:00:00"


def point_payments(conn, until: str) -> List[dict]:
    """One press of «Рассчитан» = one payment: the rows of point_paid of a point written at one moment, not cancelled; the day is the
    day of the press. A hold-back (an overpayment taken back) is a payment below 0: money back into the wallet. «Сняли с кассы» of a point
    (point_cash, item «cash:<id>», the day the point typed) is paid from the cash wallet of ДДС («Наличные у точек» by default; the owner 2026-12-09; a closed period: «наличные у точек») unless a wallet is chosen
    for it: `cash` — its comment, `author` — who wrote it."""
    default = settings(conn)["points_wallet"]
    from . import finance_dds                     # the till of a point is the cash wallet of ДДС (where its clients' cash came in)
    till = finance_dds.settings(conn)["cash_wallet"]
    shut: Dict[str, bool] = {}
    chosen = {r[0]: r[1] for r in conn.execute("SELECT pay_key, wallet FROM finance_point_paid_wallet")}
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}
    groups: Dict[str, dict] = {}
    notes = {r[0]: r[1] for r in conn.execute("SELECT paid_id, comment FROM point_cash WHERE paid_id IS NOT NULL")}   # the withdrawal rows
    for row_id, point_id, item, amount, paid_at, author in conn.execute(
            "SELECT id, point_id, item, amount, paid_at, author FROM point_paid WHERE cancelled_at IS NULL AND substr(paid_at, 1, 10) <= ? ORDER BY id",
            (until,)):
        key = "%d|%s" % (point_id, paid_at)
        cash = row_id in notes
        if cash and paid_at[:10] not in shut:           # a period closed before this rule keeps its rows (the till was «points» then)
            shut[paid_at[:10]] = conn.execute("SELECT 1 FROM finance_period WHERE start_day <= ? AND end_day >= ? AND closed_at < ? LIMIT 1",
                                              (paid_at[:10], paid_at[:10], TILL_CLOSED_BEFORE)).fetchone() is not None
        got = groups.setdefault(key, {"key": key, "point_id": point_id, "point": names.get(point_id) or "точка №%d" % point_id,
                                      "day": paid_at[:10], "amount": 0.0, "items": [], "author": author, "cash": notes[row_id] if cash else None,
                                      "wallet": chosen.get(key, (POINTS if shut[paid_at[:10]] else till) if cash else default)})
        got["amount"] = round(got["amount"] + float(amount), 2)
        got["items"].append(item)
    return [g for g in groups.values() if abs(g["amount"]) >= CENT]


@finance.locked
def set_point_wallet(conn, pay_key: str, wallet, now: str, author: str) -> None:
    """The wallet one payment to a point was paid from (another than the default of the settings)."""
    found = re.fullmatch(r"(\d+)\|(.+)", str(pay_key or ""))
    if not found or not conn.execute("SELECT 1 FROM point_paid WHERE point_id = ? AND paid_at = ? AND cancelled_at IS NULL",
                                     (int(found.group(1)), found.group(2))).fetchone():
        raise LedgerError("Такой выплаты точке нет (или расчёт отменён).")
    key = check_wallet(conn, wallet)
    finance.check_open(conn, found.group(2)[:10])
    conn.execute("INSERT INTO finance_point_paid_wallet (pay_key, wallet, author, at) VALUES (?,?,?,?) "
                 "ON CONFLICT(pay_key) DO UPDATE SET wallet = excluded.wallet, author = excluded.author, at = excluded.at",
                 (pay_key, key, author, now))
    _event(conn, now, author, "ledger", 0, "point_wallet", "Выплата точке %s: из кошелька «%s»" % (pay_key.split("|")[1], wallet_label(conn, key)))


# ---- the feed ---------------------------------------------------------------------------------------------------------------------------

def _imports(conn) -> List[dict]:
    from . import finance_split
    return finance_split.imports(conn)


def entries(conn, start: str, end: str) -> List[dict]:
    """Every row of the journal from start to end (the newest first): {src, id, day, kind, amount, article, account (a code of «Чей
    расход»), account_name, from, to, order_id, comment, file_id, author, in_dds, note}. `in_dds` False: a row the ДДС does not count
    (an accrual to the points, or a row of a day an import holds that is not the import's)."""
    from . import finance_split
    data = finance_split.settings(conn)
    names = {m["id"]: m["name"] for m in data["members"]}
    batches = _imports(conn)
    login_owner = {}
    for m in data["members"]:
        for login in m["logins"]:
            login_owner.setdefault(login, m["id"])

    def batch_of(day: str) -> Optional[int]:
        for b in batches:
            if b["start"] <= day <= b["end"]:
                return b["id"]
        return None
    out = []
    from . import finance_recipients                        # «Получатели денег»: a merged receiver, a wallet kept there (2026-12-12)
    rc = finance_recipients.context(conn)
    closed: Dict[str, bool] = {}
    # An expense of a run of a driver (delivery.add_expense, #325) is paid from the driver's money: it leaves the wallet his money lies in
    # («Получено на карту», «Забрал у точки», «Возместить водителю» — the same wallet_for), «Не указан» while he is bound to nothing. A wallet
    # chosen by hand for the row stays. Like his other rows it follows his binding of now (closed periods too: nothing stored reads it);
    # Касса never counts it (money_cash.classify: «driver»), as on master — his money is not Касса until «Сдал в кассу».
    drivers = dict(conn.execute("SELECT expense_id, driver FROM driver_expense").fetchall())
    for e in finance.list_expenses(conn, start, end):
        kind, label = finance_split.target(e, data)
        account = (finance_split.SPLIT_ACCOUNT + finance_split.account_of(data, label)) if kind == "account" else kind
        wallet = e["wallet"] or (OWN + str(e["payer"]) if e["payer"] else NONE)
        by_driver = wallet == NONE and e["id"] in drivers
        if by_driver:
            if e["day"] not in closed:
                closed[e["day"]] = finance_recipients.closed_before_auto(conn, e["day"])
            wallet = finance_recipients.wallet_for(drivers[e["id"]], login_owner, rc["kept"], rc["resolved"],
                                                   None if closed[e["day"]] else rc["auto"]) or NONE
        row = {"src": "expense", "id": e["id"], "day": e["day"], "kind": "expense", "amount": e["amount"], "article": e["article"],
               "account": account, "from": wallet, "to": OUTSIDE, "order_id": e["order_id"], "comment": e["comment"], "file_id": e["file_id"],
               "author": e["author"], "in_dds": True, "note": "", "legacy": bool(not e["wallet"] and e["payer"]), "batch_id": e["batch_id"],
               "split_to": e["split_to"], "driver": drivers[e["id"]] if by_driver else ""}
        batch = batch_of(e["day"])
        if batch is not None and e["batch_id"] != batch:
            row.update(in_dds=False, note="день проверенного периода: считается расход из импорта")
        elif e["article"] == finance_split.POINTS_ARTICLE:
            row.update(in_dds=False, note="начисление точкам: в ДДС — выплаты из раздела «Выплаты точкам»")
        elif row["legacy"]:
            row["note"] = "до кошельков: «Кто платил»"
        out.append(row)
    for r in finance.list_receipts(conn, start, end):
        if r["day"] not in closed:                           # the wallet by the kind (2026-12-14): not on a day of a period closed before it
            closed[r["day"]] = finance_recipients.closed_before_auto(conn, r["day"])
        wallet = finance_recipients.wallet_for(r["receiver"], login_owner, rc["kept"], rc["resolved"],
                                               None if closed[r["day"]] else rc["auto"])
        out.append({"src": "receipt", "id": r["id"], "day": r["day"], "kind": "income", "amount": r["amount"], "article": RECEIPT_ARTICLE,
                    "account": "", "from": OUTSIDE, "to": wallet or NONE, "order_id": r["order_id"], "comment": r["comment"],
                    "file_id": None, "author": r["author"], "in_dds": True, "receiver": r["receiver"],
                    "note": "" if wallet else "получатель %s не привязан к кошельку — выберите кошелёк: «ДДС → Кошельки → Получатели денег»"
                    % r["receiver"]})
    for a in conn.execute("SELECT id, day, giver, holder, amount, comment, batch_id, author, file_id FROM finance_advance "
                          "WHERE deleted_at = '' AND day BETWEEN ? AND ?", (start, end)):
        row = {"src": "advance", "id": a[0], "day": a[1], "kind": "transfer", "amount": a[4], "article": ADVANCE_ARTICLE, "account": "",
               "from": OWN + str(a[2]), "to": GIVEN + str(a[3]), "order_id": None, "comment": a[5], "file_id": a[8], "author": a[7],
               "in_dds": True, "note": "", "batch_id": a[6]}
        batch = batch_of(a[1])
        if batch is not None and a[6] != batch:
            row.update(in_dds=False, note="день проверенного периода: считается запись из импорта")
        out.append(row)
    for o in conn.execute("SELECT %s FROM finance_op WHERE deleted_at = '' AND day BETWEEN ? AND ?" % ", ".join(OP_FIELDS), (start, end)):
        r = dict(zip(OP_FIELDS, o))
        out.append({"src": "op", "id": r["id"], "day": r["day"], "kind": r["kind"], "amount": r["amount"], "article": r["article"],
                    "account": r["account"], "from": r["wallet_from"], "to": r["wallet_to"], "order_id": r["order_id"], "comment": r["comment"],
                    "file_id": r["file_id"], "author": r["author"], "in_dds": True, "note": ""})
    from . import money_cash                                 # «Сдал в кассу» (the owner 2026-12-15): into «Общая касса»
    out.extend(money_cash.ledger_rows(conn, start, end))
    from . import delivery                                   # a driver took a B2B partner's cash (2026-12-18): into his money
    out.extend(delivery.ledger_rows(conn, start, end))
    from . import money_refund                               # «Вернули клиенту» (the owner 2026-12-16): «приход» below 0
    out.extend(money_refund.ledger_rows(conn, start, end))
    from . import finance_dds
    for a in finance_dds.stored(conn, start, end):
        out.append({"src": "auto", "id": a["key"], "day": a["day"], "kind": a["kind"], "amount": a["amount"], "article": a["article"],
                    "account": "", "from": a["wallet_from"], "to": a["wallet_to"], "order_id": a["order_id"], "comment": a["comment"],
                    "file_id": None, "author": "", "in_dds": True, "note": "считает панель по продаже заказа"})
    for p in point_payments(conn, end):
        if p["day"] < start:
            continue
        orders_of = [int(i.split(":")[1]) for i in p["items"] if i.startswith("order:") and i.split(":")[1].isdigit()]
        cash = p.get("cash") is not None                     # «Сняли с кассы»: the point itself, its day, its author
        comment = ("Точка «%s»: сняли с кассы%s" % (p["point"], " — " + p["cash"] if p["cash"] else "")) if cash else \
            "Точка «%s»: позиций %d" % (p["point"], len(p["items"]))
        out.append({"src": "point", "id": p["key"], "day": p["day"], "kind": "expense", "amount": p["amount"], "article": POINT_PAID_ARTICLE,
                    "account": finance_split.SPLIT_POINTS, "from": p["wallet"], "to": OUTSIDE,
                    "order_id": orders_of[0] if len(orders_of) == 1 else None, "comment": comment,
                    "file_id": None, "author": p.get("author", "") if cash else "", "in_dds": True,
                    "note": "«Сняли с кассы» (точка)" if cash else "из раздела «Выплаты точкам» (Рассчитан)", "point_id": p["point_id"]})
    for row in out:
        row["account_name"] = finance_split.split_label(row["account"]) if row["account"] else "—"
        row["from_name"] = wallet_label(conn, row["from"], names) if row["from"] else "извне"
        row["to_name"] = wallet_label(conn, row["to"], names) if row["to"] else "наружу"
    out.sort(key=lambda r: (r["day"], str(r["src"]), str(r["id"])), reverse=True)
    return out


def filtered(rows: List[dict], kind: str = "", article: str = "", wallet: str = "", account: str = "", order: str = "") -> List[dict]:
    out = rows
    if kind:
        out = [r for r in out if r["kind"] == kind]
    if article:
        out = [r for r in out if r["article"] == article]
    if wallet:
        out = [r for r in out if wallet in (r["from"], r["to"])]
    if account:
        out = [r for r in out if r["account"] == account]
    if order:
        number = order.lstrip("№").strip()
        out = [r for r in out if str(r["order_id"] or "") == number]
    return out


# ---- ДДС --------------------------------------------------------------------------------------------------------------------------------

def _next(day: str) -> str:
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def bucket(day: str, group: str) -> str:
    if group == "month":
        return day[:7]
    if group == "week":
        d = date.fromisoformat(day)
        return (d - timedelta(days=d.weekday())).isoformat()
    return day


def bucket_name(key: str, group: str) -> str:
    months = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")
    if group == "month":
        return "%s %s" % (months[int(key[5:7]) - 1], key[:4])
    if group == "week":
        return "неделя с %s" % _ru_day(key)
    return _ru_day(key)


def is_money(key: str) -> bool:
    """The money of the business: the wallets of the participants, the points' cash, «Не указан». The supplier is a count, not money (the
    owner 2026-12-01: «долг / депозит у поставщика»), the outside is the world."""
    return key not in (OUTSIDE, SUPPLIER)


SECTIONS = (("clients", "Поступления от клиентов"), ("work", "Выплаты по работе"), ("owners", "Деньги участников"))
OWNER_ARTICLES = ("Вложения в оборот",)
SUPPLIER_LINE = "Поставщику (оплата − возврат)"
POINTS_LINE = "Точкам («Рассчитан» в разделе «Выплаты точкам»)"


def _line(r: dict) -> Tuple[str, str, float]:
    """(section, line, signed amount) of a row that comes into the money or goes out of it."""
    if is_money(r["to"]):
        if r["from"] == SUPPLIER:
            return "work", SUPPLIER_LINE, r["amount"]
        return ("owners" if r["article"] in OWNER_ARTICLES else "clients"), r["article"], r["amount"]
    if r["to"] == SUPPLIER:
        return "work", SUPPLIER_LINE, -r["amount"]
    if r["src"] == "point":
        return "work", POINTS_LINE, -r["amount"]
    return "work", r["article"], -r["amount"]


def _buckets(start: str, end: str, group: str) -> List[Tuple[str, str, str]]:
    """[(key, first day, last day)] covering the period, each cut to it."""
    out, day = [], start
    while day <= end:
        key = bucket(day, group)
        if group == "month":
            first = date.fromisoformat(key + "-01")
            last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        elif group == "week":
            first = date.fromisoformat(key)
            last = first + timedelta(days=6)
        else:
            first = last = date.fromisoformat(day)
        last_day = min(last.isoformat(), end)
        out.append((key, max(first.isoformat(), start), last_day))
        day = _next(last_day)
    return out


def dds(conn, start: str, end: str, group: str = "day", now: str = "") -> dict:
    """ДДС of the period (see the module). Every sum in rubles rounded to kopecks. The rows the panel counts (finance_dds) are made anew
    first (not committed: the caller commits)."""
    from . import finance_dds, finance_split
    start, end = finance_split.check_period(start, end)
    group = group if group in ("day", "week", "month") else "day"
    auto = finance_dds.refresh(conn, now)
    names = _members(conn)
    rows = [r for r in entries(conn, "2000-01-01", end) if r["in_dds"]]
    opens = sorted(list_open(conn), key=lambda o: (o["day"], o["id"]))
    keys = [w["key"] for w in wallets(conn, names)]
    used = {r["from"] for r in rows} | {r["to"] for r in rows} | {o["wallet"] for o in opens}
    keys += sorted(k for k in used if k and k not in keys)

    timeline = sorted([(o["day"], 0, o["id"], o) for o in opens] + [(r["day"], 1, i, r) for i, r in enumerate(rows)], key=lambda t: t[:3])

    def balances_at(days: List[str]) -> Dict[str, Dict[str, float]]:
        """Every wallet's balance at the start of each day: its last balance typed on or before the day + the rows from then (one pass)."""
        total: Dict[str, float] = {}
        out, i = {}, 0
        for day in sorted(set(days)):
            while i < len(timeline) and (timeline[i][0] < day or (timeline[i][0] == day and timeline[i][1] == 0)):
                _, typed, _, x = timeline[i]
                if typed == 0:
                    total[x["wallet"]] = x["amount"]
                else:
                    if x["from"]:
                        total[x["from"]] = total.get(x["from"], 0.0) - x["amount"]
                    if x["to"]:
                        total[x["to"]] = total.get(x["to"], 0.0) + x["amount"]
                i += 1
            out[day] = dict(total)
        return out
    period = [r for r in rows if start <= r["day"] <= end]
    cuts = _buckets(start, end, group)
    at = balances_at([start, _next(end)] + [a for _, a, _ in cuts] + [_next(b) for _, _, b in cuts])
    first, last = at[start], at[_next(end)]
    table = []
    for key in keys:
        got_in = sum(r["amount"] for r in period if r["to"] == key)
        got_out = sum(r["amount"] for r in period if r["from"] == key)
        a, b = first.get(key, 0.0), last.get(key, 0.0)
        if key == NONE and not any(abs(x) >= CENT for x in (a, b, got_in, got_out)):
            continue
        table.append({"key": key, "name": wallet_label(conn, key, names), "start": round(a, 2), "in": round(got_in, 2),
                      "out": round(got_out, 2), "end": round(b, 2), "typed": round(b - a - got_in + got_out, 2), "money": is_money(key)})
    money = [t for t in table if t["money"]]
    # «Деньги»: only the wallets of the business; a transfer between them is the «in» of one and the «out» of another, summed it would show
    # money that never came; the supplier is apart (the owner 2026-12-01)
    total = {k: round(sum(t[k] for t in money), 2) for k in ("start", "end", "typed")}
    inflow = [r for r in period if is_money(r["to"]) and not is_money(r["from"])]
    outflow = [r for r in period if is_money(r["from"]) and not is_money(r["to"])]
    moves = [r for r in period if is_money(r["from"]) and is_money(r["to"])]
    total["in"] = round(sum(r["amount"] for r in inflow), 2)
    total["out"] = round(sum(r["amount"] for r in outflow), 2)
    sup = next((t for t in table if t["key"] == SUPPLIER), None)
    supplier = {"start": sup["start"], "end": sup["end"], "typed": sup["typed"],
                "bought": round(sum(r["amount"] for r in period if r["from"] == SUPPLIER and r["src"] == "auto"), 2),
                "paid": round(sum(r["amount"] for r in period if r["to"] == SUPPLIER and is_money(r["from"])), 2),
                "back": round(sum(r["amount"] for r in period if r["from"] == SUPPLIER and is_money(r["to"])), 2)}
    supplier["other"] = round(sup["out"] - supplier["bought"] - supplier["back"], 2)
    # by day / week / month: what came into the money, what went out, the moves between the wallets
    by_bucket = []
    for key, a, b in cuts:
        inside = lambda rs: [r for r in rs if a <= r["day"] <= b]          # noqa: E731
        i, o, t = (round(sum(r["amount"] for r in inside(rs)), 2) for rs in (inflow, outflow, moves))
        if i or o or t:
            by_bucket.append({"key": key, "name": bucket_name(key, group), "income": i, "expense": o, "transfer": t, "net": round(i - o, 2)})
    # «Отчёт по статьям»: the lines × the buckets
    lines: Dict[Tuple[str, str], Dict[str, float]] = {}
    for r in inflow + outflow:
        section, name, amount = _line(r)
        cell = lines.setdefault((section, name), {})
        k = bucket(r["day"], group)
        cell[k] = round(cell.get(k, 0.0) + amount, 2)
    cols = [{"key": k, "name": bucket_name(k, group), "first": a, "last": b} for k, a, b in cuts]
    starts = {c["key"]: round(sum(v for w, v in at[c["first"]].items() if is_money(w)), 2) for c in cols}
    ends = {c["key"]: round(sum(v for w, v in at[_next(c["last"])].items() if is_money(w)), 2) for c in cols}
    report = {"cols": cols, "start": starts, "end": ends, "sections": []}
    for code, title in SECTIONS:
        items = sorted(((name, cells) for (s, name), cells in lines.items() if s == code), key=lambda x: sum(abs(v) for v in x[1].values()), reverse=True)
        sums = {c["key"]: round(sum(cells.get(c["key"], 0.0) for _, cells in items), 2) for c in cols}
        report["sections"].append({"code": code, "title": title, "sums": sums, "total": round(sum(sums.values()), 2),
                                   "lines": [{"name": n, "cells": cells, "total": round(sum(cells.values()), 2)} for n, cells in items]})
    report["net"] = {c["key"]: round(sum(s["sums"][c["key"]] for s in report["sections"]), 2) for c in cols}
    report["typed"] = {c["key"]: round(ends[c["key"]] - starts[c["key"]] - report["net"][c["key"]], 2) for c in cols}
    pairs: Dict[Tuple[str, str, str], dict] = {}
    for r in moves:
        got = pairs.setdefault((r["article"], r["from"], r["to"]), {"article": r["article"], "from": wallet_label(conn, r["from"], names),
                                                                     "to": wallet_label(conn, r["to"], names), "count": 0, "amount": 0.0})
        got["count"] += 1
        got["amount"] = round(got["amount"] + r["amount"], 2)
    arts: Dict[Tuple[str, str], dict] = {}
    for r in period:
        got = arts.setdefault((r["kind"], r["article"]), {"kind": r["kind"], "kind_name": KINDS[r["kind"]], "article": r["article"],
                                                         "count": 0, "amount": 0.0})
        got["count"] += 1
        got["amount"] = round(got["amount"] + r["amount"], 2)
    by_article = sorted(arts.values(), key=lambda a: (list(KINDS).index(a["kind"]), -a["amount"], a["article"]))
    income = round(sum(r["amount"] for r in inflow if r["from"] == OUTSIDE), 2)
    points_paid = round(sum(r["amount"] for r in outflow if r["src"] == "point"), 2)
    spent = round(sum(r["amount"] for r in outflow if r["src"] == "expense"), 2)
    spent_points = round(sum(r["amount"] for r in outflow if r["src"] == "expense" and r["account"] == "points"), 2)
    supplier_net = round(supplier["paid"] - supplier["back"], 2)
    flow = round(total["in"] - total["out"], 2)
    result = {"start": start, "end": end, "group": group, "wallets": table, "total": total, "supplier": supplier, "by_bucket": by_bucket,
              "by_article": by_article, "report": report, "moves": sorted(pairs.values(), key=lambda p: -p["amount"]),
              "income": income, "spent": spent, "points_paid": points_paid, "supplier_paid": supplier_net, "flow": flow,
              "transfers": round(sum(r["amount"] for r in moves), 2), "auto": auto,
              "out_of_dds": [r for r in entries(conn, start, end) if not r["in_dds"]]}
    result["match"] = match(conn, start, end, income, spent, points_paid, flow, spent_points, supplier_net, supplier["bought"])
    return result


def match(conn, start: str, end: str, income: float, spent: float, points_paid: float, flow: float, spent_points: float = 0.0,
          supplier_paid: float = 0.0, bought: float = 0.0) -> dict:
    """«Наценка ↔ деньги»: the net profit of the split for the period against the change of the money (what came in − what went out; the
    moves between the wallets change nothing), the difference line by line. Each line is a sum that is in one and not in the other:
    net − flow = (revenue − income) − (bought − paid to the supplier) − (revenue − profit − bought) − (expenses − paid) − (to the points −
    paid to the points) + corrections. An expense shared as the points' (not «Выплата точкам») paid from a wallet is a payment to the points
    here (`spent_points`)."""
    from . import finance_split
    try:
        r = finance_split.compute(conn, start, end)
    except FinanceError as err:
        return {"error": str(err)}
    t = r["total"]
    expenses = round(r["by_kind"]["account"] + r["by_kind"]["common"], 2)
    points = round(r["by_kind"]["points"], 2)
    lines = [
        {"name": "Выручка продаж − деньги клиентов в ДДС", "amount": round(t["revenue"] - income, 2),
         "why": "выручка периода %s, пришло извне %s: клиенты ещё не заплатили, заплатили в другом периоде (предоплата), или продажи до начала "
                "авто-учёта денег клиентов" % (_money(t["revenue"]), _money(income))},
        {"name": "Закупили у поставщика − оплатили ему", "amount": -round(bought - supplier_paid, 2),
         "why": "закупка проданного %s, оплачено поставщику (за вычетом возвратов) %s: долг поставщику %s" % (
             _money(bought), _money(supplier_paid), "вырос" if bought > supplier_paid else "уменьшился")},
        {"name": "Прочее в наценке", "amount": -round(t["revenue"] - t["profit"] - bought, 2),
         "why": "выручка − наценка − закупка: комиссии и бонусы в расчёте наценки, закупка продаж до начала авто-учёта"},
        {"name": "Расходы раздела − оплачено в ДДС", "amount": -round(expenses - (spent - spent_points), 2),
         "why": "расходы аккаунтов и общие %s, оплачено расходов в ДДС %s" % (_money(expenses), _money(spent - spent_points))},
        {"name": "Точкам по разделу − выплачено точкам", "amount": -round(points - points_paid - spent_points, 2),
         "why": "начислено точкам в разделе %s, выплачено по разделу «Выплаты точкам» %s%s" % (
             _money(points), _money(points_paid), (", другими расходами точкам %s" % _money(spent_points)) if spent_points else "")},
        {"name": "Корректировки раздела", "amount": round(t["adjust"], 2), "why": "правки закрытых периодов, внесённые в этот период"},
    ]
    explained = round(sum(l["amount"] for l in lines), 2)
    diff = round(t["net"] - flow, 2)
    return {"error": "", "net": t["net"], "flow": flow, "diff": diff, "lines": [l for l in lines if abs(l["amount"]) >= CENT],
            "rest": round(diff - explained, 2)}


# ---- .xlsx ------------------------------------------------------------------------------------------------------------------------------

def _book():
    import openpyxl
    return openpyxl.Workbook()


def _bytes(book) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _bold(ws, row: int) -> None:
    from openpyxl.styles import Font
    for cell in ws[row]:
        cell.font = Font(bold=True)


JOURNAL = None                         # the fields of «Выгрузить» of the journal (journal_spec)


def journal_spec():
    """«Журнал операций» for «Выгрузить» (export_any, the owner 2026-12-10): the columns of the file of before, in its order."""
    from . import export_any
    from .export_any import OFFICE, Field
    global JOURNAL
    if JOURNAL is None:
        JOURNAL = export_any.Spec("fin_journal", "Журнал операций", [
            Field(k, h, OFFICE, w) for k, h, w in (("day", "Дата", 12), ("kind", "Тип", 10), ("article", "Статья", 26), ("amount", "Сумма, ₽", 12),
                                                  ("from", "Откуда", 28), ("to", "Куда", 28), ("account", "Аккаунт", 18), ("order", "Заказ", 8),
                                                  ("comment", "Комментарий", 40), ("in_dds", "В ДДС", 7), ("note", "Пометка", 40), ("author", "Кто внёс", 14))],
            filename="zhurnal")
    return JOURNAL


def journal_rows(rows: List[dict]):
    """The journal's rows for the file, by day as journal_xlsx wrote them."""
    for r in sorted(rows, key=lambda x: (x["day"], str(x["src"]), str(x["id"]))):
        yield {"day": _ru_day(r["day"]), "kind": KINDS[r["kind"]], "article": r["article"], "amount": r["amount"], "from": r["from_name"],
               "to": r["to_name"], "account": r["account_name"], "order": r["order_id"] or "", "comment": r["comment"],
               "in_dds": "да" if r["in_dds"] else "нет", "note": r["note"], "author": r["author"]}


def journal_xlsx(rows: List[dict], start: str, end: str) -> bytes:
    from .finance_split import _cell
    book = _book()
    ws = book.active
    ws.title = "Журнал операций"
    ws.append(["Журнал операций %s–%s" % (_ru_day(start), _ru_day(end))])
    ws.append(["Дата", "Тип", "Статья", "Сумма, ₽", "Откуда", "Куда", "Аккаунт", "Заказ", "Комментарий", "В ДДС", "Пометка", "Кто внёс"])
    _bold(ws, 2)
    for r in sorted(rows, key=lambda x: (x["day"], str(x["src"]), str(x["id"]))):
        ws.append([_ru_day(r["day"]), KINDS[r["kind"]], _cell(r["article"]), r["amount"], _cell(r["from_name"]), _cell(r["to_name"]),
                   _cell(r["account_name"]), r["order_id"] or "", _cell(r["comment"]), "да" if r["in_dds"] else "нет", _cell(r["note"]),
                   _cell(r["author"])])
    for col, width in zip("ABCDEFGHIJKL", (12, 10, 26, 12, 28, 28, 18, 8, 40, 7, 40, 14)):
        ws.column_dimensions[col].width = width
    return _bytes(book)


def without_purchase(rows: List[dict]) -> List[dict]:
    """The journal for who may not see the purchase: without the rows the panel counts by the sold orders («Закупка у поставщика»)."""
    return [r for r in rows if not (r["src"] == "auto" and r["from"] == SUPPLIER)]


def dds_xlsx(result: dict, purchase: bool = True, profit: bool = True) -> bytes:
    """The book of ДДС; `purchase` / `profit` False («Роли и права»): without the supplier's account and the purchase of the sold orders,
    without the sheet that ties the net profit to the money (it holds both)."""
    from .finance_dds import ART_BUY
    from .finance_split import _cell
    book = _book()
    ws = book.active
    ws.title = "Кошельки"
    ws.append(["ДДС %s–%s" % (_ru_day(result["start"]), _ru_day(result["end"]))])
    ws.append(["Кошелёк", "На начало, ₽", "Пришло, ₽", "Ушло, ₽", "Введён остаток, ₽", "На конец, ₽"])
    _bold(ws, 2)
    for w in [w for w in result["wallets"] if w["money"]] + [dict(result["total"], name="Итого деньги")]:
        ws.append([_cell(w["name"]), w["start"], w["in"], w["out"], w["typed"], w["end"]])
    if purchase:
        s = result["supplier"]
        ws.append([])
        ws.append(["Поставщик (не наши деньги, расчёт): больше 0 — депозит, меньше 0 — долг"])
        ws.append(["На начало, ₽", s["start"]])
        ws.append(["Закупили (по проданным заказам), ₽", -s["bought"]])
        ws.append(["Оплатили, ₽", s["paid"]])
        ws.append(["Вернул поставщик, ₽", -s["back"]])
        ws.append(["На конец, ₽", s["end"]])
    ws.column_dimensions["A"].width = 40
    rep = result["report"]
    wr = book.create_sheet("Отчёт по статьям")
    wr.append(["Статья"] + [_cell(c["name"]) for c in rep["cols"]] + ["Итого"])
    _bold(wr, 1)
    first, last = rep["cols"][0]["key"], rep["cols"][-1]["key"]
    wr.append(["Деньги на начало"] + [rep["start"][c["key"]] for c in rep["cols"]] + [rep["start"][first]])
    for sec in rep["sections"]:
        wr.append([sec["title"]] + [sec["sums"][c["key"]] for c in rep["cols"]] + [sec["total"]])
        _bold(wr, wr.max_row)
        for line in sec["lines"]:
            wr.append(["   " + _cell(line["name"])] + [line["cells"].get(c["key"], 0) for c in rep["cols"]] + [line["total"]])
    wr.append(["Чистый поток"] + [rep["net"][c["key"]] for c in rep["cols"]] + [round(sum(rep["net"].values()), 2)])
    if any(abs(v) >= CENT for v in rep["typed"].values()):
        wr.append(["Введён остаток"] + [rep["typed"][c["key"]] for c in rep["cols"]] + [round(sum(rep["typed"].values()), 2)])
    wr.append(["Деньги на конец"] + [rep["end"][c["key"]] for c in rep["cols"]] + [rep["end"][last]])
    _bold(wr, wr.max_row)
    wr.append([])
    wr.append(["Перемещения между кошельками (итог не меняют)"])
    for m in result["moves"]:
        wr.append(["   %s: %s → %s" % (_cell(m["article"]), _cell(m["from"]), _cell(m["to"])), m["amount"]])
    wr.column_dimensions["A"].width = 48
    ws2 = book.create_sheet("По периодам")
    ws2.append(["Период", "Поступления, ₽", "Выплаты, ₽", "Чистый поток, ₽", "Переводы между кошельками, ₽"])
    _bold(ws2, 1)
    for b in result["by_bucket"]:
        ws2.append([b["name"], b["income"], b["expense"], b["net"], b["transfer"]])
    ws2.column_dimensions["A"].width = 24
    ws3 = book.create_sheet("По статьям")
    ws3.append(["Тип", "Статья", "Записей", "Сумма, ₽"])
    _bold(ws3, 1)
    for a in result["by_article"]:
        if a["article"] == ART_BUY and not purchase:
            continue
        ws3.append([a["kind_name"], _cell(a["article"]), a["count"], a["amount"]])
    ws3.column_dimensions["B"].width = 30
    if not (purchase and profit):
        return _bytes(book)
    m = result["match"]
    ws4 = book.create_sheet("Наценка и деньги")
    if m.get("error"):
        ws4.append([m["error"]])
    else:
        ws4.append(["Чистая прибыль периода (раздел прибыли), ₽", m["net"]])
        ws4.append(["Изменение денег (пришло − ушло), ₽", m["flow"]])
        ws4.append(["Разница, ₽", m["diff"]])
        ws4.append([])
        ws4.append(["Из чего разница", "Сумма, ₽", "Пояснение"])
        _bold(ws4, 5)
        for l in m["lines"]:
            ws4.append([l["name"], l["amount"], _cell(l["why"])])
        ws4.append(["Не объяснено", m["rest"], ""])
    ws4.column_dimensions["A"].width = 50
    ws4.column_dimensions["C"].width = 90
    return _bytes(book)
