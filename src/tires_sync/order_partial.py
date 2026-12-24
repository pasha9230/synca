"""«Частичная выдача» (№78, step 3 of the system map; the owner 2026-12-03): the client at the point took a part of the tyres of the order.

The order keeps its numbers (the panel's, WebMIM's, the transfer), its client and its chat, holds the pieces given and goes to the stage of
the role «Выполнено» — its sale is written by itself on the pieces given (order_autosale). The rest is split off into a new order of the
same point on the stage of the role «На ОТХ» (it lives by the rules of «На ОТХ» from then on: the seventh day, the agreement of the return,
the act МХ-3): a copy of the positions with their purchase and price, the WebMIM number and the transfer of the order (never the WebMIM id),
the client only when typed in the window (none by default, the owner 2026-12-04), no chat. Both orders get the tag
«Частично продан», one chain of orders (order_chain: the links of the card), a line in the journal of each and the audit.

The fee of the point (75 ₽ a tyre at the end of the chain, point_arrival): the sale of the order pays the pieces given; its arrival is
counted again on them (point_arrival.recount); the rest gets an arrival of its own with its pieces (the day the order came, else now): it
waits «к начислению» on «На ОТХ», pays on its return to the supplier, and a sale of it pays as any sale from «На ОТХ» (its arrival then
pays nothing). Each tyre once. No message to anybody, no rule of a stage is run (the sale is written by itself)."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import orders

TAG = "Частично продан"
KEY = "partial_issue:%d"            # app_state: the order given in part → {"rest", "given", "total", "at", "by"}
REST_KEY = "partial_rest:%d"        # app_state: the order of the rest → {"from", "pieces", "at", "by"}
ARRIVE_REST_KEY = "partial_arrive_rest:%d"     # the same of «Получил частично» (order_arrive, the owner 2026-12-20): the rest is on the way
NOTE_GIVEN = "Купили часть заказа: выдано %d шт из %d, остаток %d шт на ОТХ (заказ №%d)"   # «Примечание» of the Google table (appended)
NOTE_CAME = "Приехало частями: %d шт из %d, ещё %d шт — заказ №%d"     # order_arrive (the owner 2026-12-20)
NOTE_LATER = "Остаток заказа №%s: %d шт приезжают отдельно"
NOTE_REST = "Остаток заказа №%s: %d шт на ОТХ"
ALL_GIVEN = "Клиент забрал все шины: нажмите «Выдал»."
NONE_GIVEN = "Клиент не забрал ни одной шины: это не частичная выдача (отказ — кнопка «ОТКАЗ»)."


class PartialError(orders.OrderError):
    pass


def _label(card: dict) -> str:
    return str(card.get("webmim_number") or card["id"])


def held(card: dict) -> List[dict]:
    """The positions of the order with pieces: [{item_id, name, qty}]."""
    return [{"item_id": int(i["id"]), "name": i["name"], "qty": int(i["qty"])} for i in card["items"] if int(i["qty"]) >= 1]


def why_not(conn, card: dict) -> Optional[str]:
    """Why the order cannot be given in part now; None: it can. The same stages as «Выдал» (order_manager.ISSUE_FROM)."""
    from . import order_intercity, order_manager, order_merge, oth_sale, oth_storage
    if card["stage"].get("code") not in order_manager.ISSUE_FROM:
        return "Частичная выдача — для заказа на этапе «%s» (или в пути к точке): этот заказ на этапе «%s»." % (
            orders.stage_name(conn, "at_point"), card["stage"]["name"])
    if order_intercity.on(card):
        return "Заказ — в другой город: клиент за ним не придёт, частичной выдачи нет."
    if card.get("sale_ids"):
        return "По заказу уже записана продажа."
    if str(card.get("special_terms") or "").strip():
        return "По заказу особые условия: частичную выдачу отметит офис вручную (сумма клиента изменится)."
    if card.get("prepay") or float(card.get("prepay_amount") or 0) > 0:
        why = _prepay_why(conn, card)
        if why:
            return why
    if not card.get("point_id"):
        return "У заказа не указана точка."
    if oth_storage.is_record(conn, card["id"]):
        return "Это запись хранения: её шины продают кнопкой «Продать»."
    if order_merge.is_target(conn, card["id"]) or conn.execute("SELECT 1 FROM order_mim_extra WHERE order_id = ? LIMIT 1", (card["id"],)).fetchone():
        return "У заказа шины нескольких заказов WebMIM (объединение или доп. номер): частичную выдачу отметит офис вручную."
    if oth_sale.taken_ids(conn, card["id"]):
        return "В заказе шины, взятые с ОТХ: частичную выдачу отметит офис вручную."
    if sum(line["qty"] for line in held(card)) < 2:
        return "В заказе одна шина: частичной выдачи нет."
    if orders.role_stage(conn, "done", card) is None or orders.role_stage(conn, "oth", card) is None:
        return "В воронке нет этапа «Выполнено» или «На ОТХ»."
    return None


def _prepay_why(conn, card: dict) -> Optional[str]:
    """Why the prepayment of the order cannot be split now (the owner 2026-12-14: the part over the tyres given goes with the rest); None:
    it can. Only the ways whose money is the card's own sum: «Наличные» / not said, and «Перевод на карту» with its own row of «Получено на
    карту» in an open period. A payment from the B2B balance, rows typed in «Финансах», a closed period: the office by hand, as before."""
    from . import b2b_money, finance, order_prepay
    if not card.get("prepay"):
        return "По заказу вписана сумма предоплаты без галочки «Предоплата»: частичную выдачу отметит офис вручную."
    was = order_prepay.get(conn, card["id"])
    if was["way"] == "balance" or card["id"] in b2b_money.counted_orders(conn):
        return "Предоплата с баланса B2B-клиента: частичную выдачу отметит офис вручную."
    rows = conn.execute("SELECT id, day, amount FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (card["id"],)).fetchall()
    if conn.execute("SELECT 1 FROM money_refund WHERE order_id = ? AND deleted_at = ''", (card["id"],)).fetchone():
        return "По заказу отмечено «Вернули клиенту»: частичную выдачу отметит офис вручную."
    if any(r[0] != was["receipt_id"] for r in rows) or (rows and was["way"] != "card"):
        return "По заказу есть записи «Получено на карту» в «Финансах»: частичную выдачу отметит офис вручную."
    if rows and finance.closed_period(conn, rows[0][1]):
        return "Перевод предоплаты на карту — в закрытом периоде: частичную выдачу отметит офис вручную."
    if rows and abs(float(rows[0][2]) - float(card.get("prepay_amount") or 0)) >= order_prepay.CENT:
        return ("Сумма предоплаты в карточке не совпадает с переводом в «Получено на карту»: исправьте одну из них, затем частичная "
                "выдача.")
    return None


ISSUE_WORDS = {"none": "У выданных шин нет цены продажи: впишите цену в заказе, затем частичная выдача.", "what": "Частичная выдача",
               "kept": "выданные", "moved": "которые клиент не забрал"}
ARRIVE_WORDS = {"none": "У приехавших шин нет цены продажи: впишите цену в заказе, затем «Получил частично».", "what": "Приехало частично",
                "kept": "приехавшие", "moved": "которые ещё едут"}


def _move_prepay(conn, card: dict, new: int, now: str, author: str, names, words: dict = ISSUE_WORDS) -> Optional[float]:
    """The prepayment over the tyres given (the owner 2026-12-14) goes to the order of the rest: the order keeps the sum of its tyres, the
    rest gets the part over it with the same way; «Перевод на карту»: its row of «Получено на карту» is split in two of the same day and
    receiver (ДДС: the same money, never twice). Inside the caller's transaction. Returns the sum moved; None: nothing to move."""
    from . import finance, order_prepay
    paid = round(float(card.get("prepay_amount") or 0), 2) if card.get("prepay") else 0.0
    kept = order_prepay.order_sum(conn, card["id"])                   # the tyres given, the positions cut already
    over = round(paid - kept, 2)
    if over < order_prepay.CENT:
        return None
    if kept < order_prepay.CENT:
        raise PartialError(words["none"])
    was = order_prepay.get(conn, card["id"])
    rest_sum = order_prepay.order_sum(conn, new)
    whole = abs(over - rest_sum) < order_prepay.CENT
    label = _label(card)
    live = conn.execute("SELECT 1 FROM finance_card_receipt WHERE id = ? AND deleted_at = ''", (was["receipt_id"] or 0,)).fetchone()
    receipt = None
    if was["way"] == "card" and live:
        try:
            mine = finance.get_receipt(conn, was["receipt_id"])
            finance.update_receipt(conn, mine["id"], mine["day"], mine["receiver"], "%.2f" % kept, str(card["id"]), mine["comment"], now,
                                   author, {mine["receiver"]}, names)
            receipt = finance.add_receipt(conn, mine["day"], mine["receiver"], "%.2f" % over, str(new), order_prepay.RECEIPT_COMMENT, now,
                                          author, {mine["receiver"]}, names, add_paid=whole)["id"]
        except finance.FinanceError as err:
            raise PartialError("Предоплату не перенести: %s" % err) from None
    orders.update_card(conn, card["id"], {"prepay": "1", "prepay_amount": "%.2f" % kept}, now, author, commit=False)
    orders.update_card(conn, new, {"prepay": "1", "prepay_amount": "%.2f" % over}, now, author, commit=False, link_client=False)
    conn.execute("INSERT INTO order_prepay (order_id, way, receiver, receipt_id, full, updated_at, updated_by) VALUES (?,?,?,?,?,?,?) "
                 "ON CONFLICT(order_id) DO UPDATE SET way = excluded.way, receiver = excluded.receiver, receipt_id = excluded.receipt_id, "
                 "full = excluded.full, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                 (new, was["way"], was["receiver"] if receipt else "", receipt, int(whole), now, author))
    orders.add_event(conn, card["id"], now, author, "field", "%s: предоплата %s ₽ из %s ₽ — за %s шины; %s ₽ перенесено "
                     "в заказ остатка №%d" % (words["what"], order_prepay.rub(kept), order_prepay.rub(paid), words["kept"], order_prepay.rub(over), new))
    orders.add_event(conn, new, now, author, "field", "Предоплата %s ₽ перенесена из заказа №%s (за шины, %s)%s" % (
        order_prepay.rub(over), label, words["moved"], ", %s" % order_prepay.WAYS[was["way"]].lower() if was["way"] in order_prepay.WAYS else ""))
    return over


def origins(conn) -> Dict[int, int]:
    """The order of a rest → the order it was split off first (through rests of rests): ДДС counts the prepayment moved to a rest as the
    first order's (finance_dds: made before the counting began → in the balances typed, never a row of its own)."""
    step = {}
    for key, value in conn.execute("SELECT key, value FROM app_state WHERE key LIKE 'partial_rest:%' "
                                   "OR key LIKE 'partial_arrive_rest:%'"):
        try:
            got = json.loads(value)
            step[int(key.split(":", 1)[1])] = int(got["from"])
        except (ValueError, KeyError, TypeError):
            continue
    out = {}
    for rest in step:
        first, seen = rest, set()
        while first in step and first not in seen:
            seen.add(first)
            first = step[first]
        out[rest] = first
    return out


def _given(card: dict, given: Dict, none: str = NONE_GIVEN, whole: str = ALL_GIVEN) -> Dict[int, int]:
    """Position → the pieces the client took, checked against the order (every position of the order; one not sent: all of it)."""
    lines = {line["item_id"]: line["qty"] for line in held(card)}
    out = {}
    for item_id, qty in lines.items():
        raw = given.get(item_id, given.get(str(item_id), qty))
        text = str(raw).strip()
        if not (text.isascii() and text.isdigit()):
            raise PartialError("Количество — целое число от 0 до %d." % qty)
        pieces = int(text)
        if pieces > qty:
            raise PartialError("Позиция заказа: не больше %d шт." % qty)
        out[item_id] = pieces
    unknown = {int(k) for k in given if str(k).isdigit()} - set(lines)
    if unknown:
        raise PartialError("Такой позиции в заказе нет: обновите страницу.")
    if sum(out.values()) == 0:
        raise PartialError(none)
    if sum(out.values()) == sum(lines.values()):
        raise PartialError(whole)
    return out


def _columns(conn) -> List[str]:
    return [r[1] for r in conn.execute("PRAGMA table_info(order_item)") if r[1] not in ("id", "order_id", "qty")]


def cut(conn, card: dict, new: int, rest: Dict[int, int], lines: Dict[int, dict]) -> List[str]:
    """`rest` (position → pieces) leaves the order for the order `new`: copies of the positions with their purchase and price. Not committed.
    Returns the positions moved, in words."""
    columns = _columns(conn)
    names = []
    for item_id, pieces in rest.items():
        if conn.execute("UPDATE order_item SET qty = qty - ? WHERE id = ? AND order_id = ? AND qty >= ?",
                        (pieces, item_id, card["id"], pieces)).rowcount != 1:
            raise PartialError("Позицию только что изменили: обновите страницу.")
        conn.execute("INSERT INTO order_item (order_id, qty, %s) SELECT ?, ?, %s FROM order_item WHERE id = ?" % (
            ", ".join(columns), ", ".join(columns)), (new, pieces, item_id))
        names.append("%s × %d" % (lines[item_id]["name"], pieces))
    return names


def _add_tag(conn, card_id: int) -> None:
    row = conn.execute("SELECT tags FROM order_card WHERE id = ?", (card_id,)).fetchone()
    tags = orders.tag_list(row[0] if row else "")
    if TAG not in tags and len(tags) < orders.MAX_TAGS:
        conn.execute("UPDATE order_card SET tags = ? WHERE id = ?", (",".join(tags + [TAG]), card_id))


def issue(conn, card_id: int, given: Dict, now: str, author: str, client_name: Optional[str] = None, client_phone: Optional[str] = None,
          rest_paid: bool = False, names=None, rest_point: Optional[int] = None, rest_car: bool = False) -> int:
    """The partial issue of order `card_id`: `given` — position → pieces the client took (strings of a form are fine). `client_name`,
    `client_phone`: the client of the rest, only when typed in the window (the owner 2026-12-04: none by default; a sale from «На ОТХ»
    needs no buyer's name nor phone, orders.missing_for). A phone typed holds the client's new orders of the point while the rest is open
    (orders.open_order_conflict). The prepayment over the tyres given goes to the rest (_move_prepay; `names`: how a receiver of
    «Получено на карту» is shown in the journal). A driver at a client's address (delivery.partial_issue, the owner 2026-12-18): `rest_point`
    — the rest goes on «На ОТХ» of that point (its arrival there); `rest_car` — the rest stays in the car: «Едет на точку» with no point
    and no arrival yet (delivery.drop_to_oth gives them later). All in one transaction; then the sale of the order is written
    by itself (order_autosale). Returns the order of the rest; PartialError (an OrderError) says why not, nothing changed."""
    from . import order_autosale, order_chain, order_manager, order_sheet, point_arrival
    labels = names or (lambda key: key)                              # `names` is the list of the positions below
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                                  # a second press waits for this one, then sees the order closed
    try:
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            raise PartialError("Заказ не найден: обновите страницу.") from None
        why = why_not(conn, card)
        if why:
            raise PartialError(why)
        parts = _given(card, given)
        lines = {line["item_id"]: line for line in held(card)}
        rest = {i: lines[i]["qty"] - n for i, n in parts.items() if lines[i]["qty"] - n > 0}
        total, got, left = sum(line["qty"] for line in lines.values()), sum(parts.values()), sum(rest.values())
        oth, done = orders.role_stage(conn, "oth", card), orders.role_stage(conn, "done", card)
        rest_stage = orders.role_stage(conn, "moving", card) if rest_car else oth
        if rest_stage is None:
            raise PartialError("В воронке нет этапа «Едет на точку».")
        rest_pid = None if rest_car else int(rest_point or card["point_id"])
        label = _label(card)
        new = orders.create_card(conn, {"point_id": rest_pid or "", "responsible": orders.inherit_responsible(conn, card.get("responsible"), author),
                                        "deal_kind": card.get("deal_kind") or "webmim",
                                        "comment": "Остаток заказа №%s: клиент забрал %d шт из %d (частичная выдача)" % (label, got, total)},
                                 now, author, require_contact=False, commit=False, stage=rest_stage, many_open=True)
        name = orders._clean("client_name", client_name or "", conn)          # none by default (the owner 2026-12-04): our stock on «На ОТХ»
        phone = orders._clean("client_phone", client_phone or "", conn)
        conn.execute("UPDATE order_card SET client_name = ?, client_phone = ?, webmim_number = ?, transfer_number = ?, delivery_date = ?, "
                     "delivery_time = ?, updated_at = ? WHERE id = ?",     # the day the tyres came by: «Выполнено» of a sale from «На ОТХ» needs it
                     (name, phone, card.get("webmim_number") or "", card.get("transfer_number") or "", card.get("delivery_date") or "",
                      card.get("delivery_time") or "", now, new))
        names = cut(conn, card, new, rest, lines)
        gave = ["%s × %d" % (lines[i]["name"], n) for i, n in parts.items() if n]
        # the fee of the point: the order's arrival is its pieces given now; the rest has an arrival of its own (point_arrival)
        came = conn.execute("SELECT arrived_at FROM order_arrival WHERE order_id = ? AND arrived_at != '' AND undone_at IS NULL AND none_at IS NULL",
                            (card["id"],)).fetchone()
        point_arrival.recount(conn, card["id"])
        since = came[0] if came and str(came[0])[:10] >= point_arrival.ARRIVAL_FROM else now
        if not rest_car:
            conn.execute("INSERT INTO order_arrival (order_id, arrived_at, author, point_id, pieces) VALUES (?,?,?,?,?)",
                         (new, since, author, rest_pid, left))
        order_chain.link(conn, card["id"], new, now, author, commit=False)     # not «made_from»: the rest never writes to the order's chat
        _add_tag(conn, card["id"])
        _add_tag(conn, new)
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (KEY % card["id"], json.dumps(
            {"rest": new, "given": got, "total": total, "at": now, "by": author}, ensure_ascii=False)))
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (REST_KEY % new, json.dumps(
            {"from": int(card["id"]), "pieces": left, "at": now, "by": author}, ensure_ascii=False)))
        orders.add_event(conn, card["id"], now, author, "field", "Частичная выдача: клиент забрал %d шт из %d (%s). Остаток %d шт выделен в заказ №%d "
                         "на «%s» (%s)." % (got, total, "; ".join(gave), left, new, rest_stage["name"], "; ".join(names)), level="yellow")
        orders.add_event(conn, new, now, author, "field", "Остаток заказа №%s после частичной выдачи: %s. Клиент забрал %d шт из %d." % (
            label, "; ".join(names), got, total))
        if not rest_car:
            orders.add_event(conn, new, now, author, "field", orders.OTH_ENTERED)   # the stay on «На ОТХ» starts now (order_oth._oth_since)
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_partial_issue", json.dumps(
            {"order": int(card["id"]), "rest": new, "given": {str(k): v for k, v in parts.items()}, "moved": {str(k): v for k, v in rest.items()},
             "client": bool(name or phone)}, ensure_ascii=False)))
        if card["stage"]["code"] in order_manager.ARRIVE_FROM:       # given straight from the way (as order_manager.apply says)
            orders.add_event(conn, card["id"], now, author, "point", "Заказ выдан, минуя «%s» (был на этапе «%s»)" % (
                orders.stage_name(conn, "at_point"), card["stage"]["name"]))
        _move_prepay(conn, card, new, now, author, labels)
        if not orders.move_card(conn, card["id"], done["id"], now, author, fire_rules=False, commit=False, rest_paid=rest_paid):
            raise PartialError("Заказ только что перенесли: обновите страницу.")
        order_sheet.enroll(conn, new, now)
    except orders.OrderError as err:
        if conn.in_transaction:
            conn.rollback()
        raise PartialError(str(err)) from None
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    conn.commit()
    from . import order_call
    order_call.moved(conn, card["id"], card["stage"]["code"], "done", now, make=False)     # «Позвонить…» of «На точке» closes, as for «Выдал»
    order_autosale.on_enter(conn, card["id"], now, author)          # the sale of the pieces given, as for any «Выполнено» (the owner 2026-12-01)
    from . import order_vk_copy
    order_vk_copy.on_partial(conn, card["id"], got, total, now, author)     # the copy in the point's VK (the owner 2026-12-25), never raises
    return new


def _state(conn, key: str) -> Optional[dict]:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    if not row:
        return None
    try:
        value = json.loads(row[0])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def of(conn, card_id: int) -> Optional[dict]:
    """The partial issue the order took part in: {"role": "given"|"rest", "other": the other order, ...}; None: none."""
    given = _state(conn, KEY % int(card_id))
    if given and str(given.get("rest", "")).isdigit():
        return dict(given, role="given", other=int(given["rest"]))
    rest = _state(conn, REST_KEY % int(card_id))
    if rest and str(rest.get("from", "")).isdigit():
        return dict(rest, role="rest", other=int(rest["from"]))
    return None


def given_items(conn, card_id: int) -> set:
    """The positions of an order given in part (order_sheet.followed: their rows take the pieces given, not the old count)."""
    if _state(conn, KEY % int(card_id)) is None and _state(conn, "partial_arrive:%d" % int(card_id)) is None:
        return set()
    return {r[0] for r in conn.execute("SELECT id FROM order_item WHERE order_id = ?", (int(card_id),))}


def sheet_note(conn, card_id: int) -> str:
    """The panel's words for «Примечание» of the Google table (appended after the owner's text, order_sheet.oth_note_ops); "" — none.
    An order that is a rest and was given in part itself says both."""
    out = []
    rest = _state(conn, REST_KEY % int(card_id))
    if rest and str(rest.get("from", "")).isdigit():
        row = conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (int(rest["from"]),)).fetchone()
        out.append(NOTE_REST % ((row[0] if row and row[0] else rest["from"]), int(rest.get("pieces") or 0)))
    came = _state(conn, ARRIVE_REST_KEY % int(card_id))          # «Получил частично» (order_arrive): the rest, the order that came in part
    if came and str(came.get("from", "")).isdigit():
        row = conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (int(came["from"]),)).fetchone()
        out.append(NOTE_LATER % ((row[0] if row and row[0] else came["from"]), int(came.get("pieces") or 0)))
    for r in (_state(conn, "partial_arrive:%d" % int(card_id)) or {}).get("rests") or []:
        out.append(NOTE_CAME % (int(r["came"]), int(r["total"]), int(r["total"]) - int(r["came"]), int(r["rest"])))
    given = _state(conn, KEY % int(card_id))
    if given and str(given.get("rest", "")).isdigit():
        out.append(NOTE_GIVEN % (int(given.get("given") or 0), int(given.get("total") or 0),
                                 int(given.get("total") or 0) - int(given.get("given") or 0), int(given["rest"])))
    return "; ".join(out)
