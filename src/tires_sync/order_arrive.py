"""«Получил частично» (the owner 2026-12-20): a part of the tyres of an order came to the point, the rest is still on the way.

One function for the point («Рабочее место», beside «Приехал») and the driver (his stop at a point: «выгрузил 2 из 4»): `arrive`. The order
keeps its numbers, client and chat, holds the pieces that came and goes to «На точке» the ordinary way. The rest is split off into a linked
order (the mechanism of the partial issue, order_partial) of the same client and point on «Едет на точку»: when it comes, it is marked with
the same buttons («Приехал», or «Получил частично» again). A driver who carried the order keeps the rest in his car (delivery.split_row).

Each tyre once: the fee of the point counts the arrival of each of the two orders on its own pieces; the channel, the client a point handed
over, the level of a B2B client, the KPI see one order (`roots`). The client hears «можно забирать» once, when the rest comes (`waiting`,
`quiet`): until then the reservation of the part that came does not run either (`released`). Nothing is sent by this module."""
from __future__ import annotations

import json
from typing import Dict, List, Optional

from . import order_partial as part, orders

KEY = "partial_arrive:%d"              # app_state: the order that came in part → {"rests": [{"rest", "came", "total", "at", "by"}]}
REST_KEY = part.ARRIVE_REST_KEY        # app_state: the order of the rest → {"from", "pieces", "at", "by"}
WAY = ("placed", "moving")
ALL_CAME = "Приехали все шины: отметьте обычной кнопкой («Приехал» или «Доставил»)."
NONE_CAME = "Не приехало ни одной шины: отмечать нечего."
WAITING_NOTE = "Часть шин ещё в пути: клиенту «можно забирать» уйдёт, когда приедет остаток."


# ---- the family of an order that came in parts ------------------------------------------------------------------------------------------

def _rests(conn, card_id: int) -> List[dict]:
    return (part._state(conn, KEY % int(card_id)) or {}).get("rests") or []


def below(conn, card_id) -> Dict[int, str]:
    """The orders split off this one on its arrivals (and off those), not deleted → the role of their stage."""
    out: Dict[int, str] = {}
    todo, seen = [int(card_id)], set()
    while todo:
        for r in _rests(conn, todo.pop()):
            rest = int(r["rest"])
            if rest in seen:
                continue
            seen.add(rest)
            todo.append(rest)                                        # a deleted one too: its own rest may still be on the way
            row = conn.execute("SELECT COALESCE(NULLIF(s.role, ''), s.code, '') FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?",
                               (rest,)).fetchone()
            if row:
                out[rest] = row[0]
    return out


def waiting(conn, card_id) -> bool:
    """A part of the order is still on the way to the point."""
    return any(role in WAY for role in below(conn, card_id).values())


def quiet(conn, card_id) -> bool:
    """The client is told of the tyres by the order of the rest (now or when it comes), not by this one."""
    return any(role in WAY + ("at_point", "done") for role in below(conn, card_id).values())


def roots(conn) -> Dict[int, int]:
    """The order of a rest of an arrival → the client's one order it was split off first: counted once with it."""
    step = {}
    for key, value in conn.execute("SELECT key, value FROM app_state WHERE key LIKE 'partial_arrive_rest:%'"):
        try:
            step[int(key.split(":", 1)[1])] = int(json.loads(value)["from"])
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


def root_of(conn, card_id) -> int:
    """The client's one order a rest of an arrival was split off first (the order itself when it is none)."""
    here, seen = int(card_id), set()
    while here not in seen:
        seen.add(here)
        up = part._state(conn, REST_KEY % here)
        if not up or not str(up.get("from", "")).isdigit():
            break
        here = int(up["from"])
    return here


def families(conn, ids: List[int]) -> List[int]:
    """The orders of a list counted once per client's order: of the parts of one (they keep its number of WebMIM) — the first order, or the
    one of them that is there. The order of the list stays."""
    if len(ids) < 2:
        return list(ids)
    first, out = roots(conn), {}
    for i in ids:
        top = first.get(i, i)
        if top not in out or i == top:
            out[top] = i
    return list(out.values())


def shown_stage(conn, card_id, code: str):
    """(stage code, the order it is read from) the buyer sees of an order that came in parts: not «можно забирать» nor «выполнен» while a
    part is on the way, «можно забирать» while one lies at the point."""
    if code in ("at_point", "done", "shipped"):
        parts = below(conn, card_id)
        for roles, shown in ((WAY, "moving"), (("at_point",), "at_point")):
            there = [i for i, role in sorted(parts.items()) if role in roles]
            if there and shown != code:
                return shown, there[0]
    return code, int(card_id)


def meant(conn, found: List[int], target: Optional[str]) -> List[int]:
    """The orders of one number that came in parts: «приехал» is about the one on the way, «выдал» — the one at the point. The only one
    fitting the word, else all of them (the administrator decides, as for any two orders of one number)."""
    first = roots(conn)
    if len({first.get(i, i) for i in found}) != 1:
        return found
    wanted = {"at_point": WAY, "done": ("at_point",)}.get(target or "", ())
    fit = [i for i in found if orders.get_card(conn, i)["stage"].get("code") in wanted]
    return fit if len(fit) == 1 else found


def is_rest(conn, card_id) -> bool:
    return part._state(conn, REST_KEY % int(card_id)) is not None


def released(conn, card_id, now: str, author: str) -> None:
    """orders.move_card, in its transaction: a rest left the way (it came, or will not come) — the reservation of the parts lying at the
    point starts now, from the day the client can take the whole order."""
    up = part._state(conn, REST_KEY % int(card_id))
    seen = set()
    while up and str(up.get("from", "")).isdigit() and int(up["from"]) not in seen:
        first = int(up["from"])
        seen.add(first)
        row = conn.execute("SELECT reserve_until FROM order_card WHERE id = ?", (first,)).fetchone()
        if row and not row[0] and not waiting(conn, first):
            card = orders.get_card(conn, first)
            if card["stage"].get("code") == "at_point":
                orders._start_reserve(conn, card, now, author)
        up = part._state(conn, REST_KEY % first)


def lines(conn, card_id) -> List[dict]:
    """What the office sees in the card: [{text, order}] — «Приехало 2 из 4, остаток 2 шт — заказ №…» of the order, «Остаток заказа №…»."""
    out = []
    for r in _rests(conn, card_id):
        row = conn.execute("SELECT s.name FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE c.id = ?", (int(r["rest"]),)).fetchone()
        out.append({"text": "Приехало %d шт из %d, остаток %d шт — заказ №%d%s" % (
            r["came"], r["total"], r["total"] - r["came"], r["rest"], " («%s»)" % row[0] if row else " (удалён)"), "order": int(r["rest"]) if row else None})
    up = part._state(conn, REST_KEY % int(card_id))
    if up:
        there = conn.execute("SELECT 1 FROM order_card WHERE id = ?", (int(up["from"]),)).fetchone()
        out.append({"text": "Остаток заказа №%d: %d шт едут отдельно от первой части" % (up["from"], up["pieces"]), "order": int(up["from"]) if there else None})
    return out


# ---- the mark --------------------------------------------------------------------------------------------------------------------------

def why_not(conn, card: dict) -> Optional[str]:
    """Why the order cannot come in part now; None: it can. The stages of «Приехал»; the refusals of the partial issue (its money or its
    numbers cannot be split by themselves: the office by hand)."""
    from . import order_intercity, order_manager, order_merge, oth_sale, oth_storage
    if card["stage"].get("code") not in order_manager.ARRIVE_FROM:
        return "«Получил частично» — для заказа, который едет на точку: этот заказ на этапе «%s»." % card["stage"]["name"]
    if not card.get("point_id"):
        return "У заказа не указана точка."
    if order_intercity.on(card):
        return "Заказ — в другой город: частичный приезд отметит офис вручную."
    if card.get("sale_ids"):
        return "По заказу уже записана продажа."
    if str(card.get("special_terms") or "").strip():
        return "По заказу особые условия: частичный приезд отметит офис вручную (сумма клиента изменится)."
    if card.get("prepay") or float(card.get("prepay_amount") or 0) > 0:
        why = part._prepay_why(conn, card)
        if why:
            return why.replace("частичную выдачу", "частичный приезд").replace("частичная выдача", "частичный приезд")
    if oth_storage.is_record(conn, card["id"]):
        return "Это запись хранения: её шины уже на точке."
    if order_merge.is_target(conn, card["id"]) or conn.execute("SELECT 1 FROM order_mim_extra WHERE order_id = ? LIMIT 1", (card["id"],)).fetchone():
        return "У заказа шины нескольких заказов WebMIM (объединение или доп. номер): частичный приезд отметит офис вручную."
    if oth_sale.taken_ids(conn, card["id"]):
        return "В заказе шины, взятые с ОТХ: частичный приезд отметит офис вручную."
    if sum(line["qty"] for line in part.held(card)) < 2:
        return "В заказе одна шина: нажмите «Приехал»."
    if orders.role_stage(conn, "moving", card) is None or orders.role_stage(conn, "at_point", card) is None:
        return "В воронке нет этапа «Едет на точку» или «На точке»."
    return None


def _same_channel(conn, first: int, rest: int) -> None:
    """The rest has no chat of its own: it stays in the channel «Деление прибыли» counts the order in."""
    from . import order_channel
    found = order_channel.of_orders(conn, [first, rest])
    mine = (found.get(first) or {}).get("id")
    if mine and (found.get(rest) or {}).get("id") != mine:
        conn.execute("UPDATE order_card SET sale_channel = ? WHERE id = ?", (mine, rest))


def arrive(conn, card_id: int, came: Dict, now: str, author: str, names=None) -> int:
    """A part of order `card_id` came to its point: `came` — position → pieces (strings of a form are fine; every position is needed). All in
    one transaction. Returns the order of the rest; PartialError (an OrderError) says why not, nothing changed."""
    from . import b2b_money, delivery, order_chain, order_sheet
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                                  # a second press waits for this one, then sees the order at the point
    try:
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            raise part.PartialError("Заказ не найден: обновите страницу.") from None
        why = why_not(conn, card)
        if why:
            raise part.PartialError(why)
        parts = part._given(card, came, NONE_CAME, ALL_CAME)
        held = {line["item_id"]: line for line in part.held(card)}
        rest = {i: held[i]["qty"] - n for i, n in parts.items() if held[i]["qty"] - n > 0}
        total, got, left = sum(line["qty"] for line in held.values()), sum(parts.values()), sum(rest.values())
        way, here = orders.role_stage(conn, "moving", card), orders.role_stage(conn, "at_point", card)
        new = orders.create_card(conn, {
            "client_name": card.get("client_name") or "", "client_phone": card.get("client_phone") or "", "avito_chat": card.get("avito_chat") or "",
            "point_id": card["point_id"], "source": card.get("source") or "", "deal_kind": card.get("deal_kind") or "",
            "responsible": orders.inherit_responsible(conn, card.get("responsible"), author), "receipt_needed": card.get("receipt_needed") or "",
            "comment": "Остаток заказа №%s: едет %d шт из %d, остальное уже на точке" % (part._label(card), left, total)},
            now, author, require_contact=False, commit=False, stage=way, many_open=True)
        conn.execute("UPDATE order_card SET (webmim_number, transfer_number, supplier_number, delivery_date, delivery_time, sale_channel) = (SELECT "
                     "webmim_number, transfer_number, supplier_number, delivery_date, delivery_time, sale_channel FROM order_card WHERE id = ?), "
                     "updated_at = ? WHERE id = ?", (card["id"], now, new))
        names_left = part.cut(conn, card, new, rest, held)
        conn.execute("INSERT INTO shop_order (order_id, login, created_at, way, place) SELECT ?, login, created_at, way, place FROM shop_order "
                     "WHERE order_id = ?", (new, card["id"]))
        goods = [r[0] for r in conn.execute("SELECT DISTINCT goods_id FROM order_item WHERE order_id = ?", (new,))]
        conn.execute("INSERT INTO b2b_program_line (order_id, goods_id, login, tier, rec_unit, price_unit, guarded, created_at) SELECT ?, goods_id, "
                     "login, tier, rec_unit, price_unit, guarded, created_at FROM b2b_program_line WHERE order_id = ? AND goods_id IN (%s)"
                     % ",".join("?" * len(goods)), [new, card["id"]] + goods)
        order_chain.link(conn, card["id"], new, now, author, commit=False, made_from=card["id"])     # the same client: the same chat
        _same_channel(conn, card["id"], new)
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (KEY % card["id"], json.dumps({"rests": _rests(conn, card["id"]) + [
            {"rest": new, "came": got, "total": total, "at": now, "by": author}]}, ensure_ascii=False)))
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (REST_KEY % new, json.dumps(
            {"from": int(card["id"]), "pieces": left, "at": now, "by": author}, ensure_ascii=False)))
        part._move_prepay(conn, card, new, now, author, names or (lambda key: key), part.ARRIVE_WORDS)
        b2b_money.move_over(conn, card["id"], new, now, author)
        ahead = bool(card["reserve_until"]) and card["reserve_until"] >= now[:10]
        if not orders.move_card(conn, card["id"], here["id"], now, author, fire_rules=False, commit=False):
            raise part.PartialError("Заказ только что перенесли: обновите страницу.")
        if not ahead:                                                # a date the managers set stays; else it runs from the day the rest comes
            conn.execute("UPDATE order_card SET reserve_until = '' WHERE id = ?", (card["id"],))
            orders.add_event(conn, card["id"], now, author, "field", "Резерв начнётся, когда приедет остаток (заказ №%d)" % new)
        gave = "; ".join("%s × %d" % (held[i]["name"], n) for i, n in parts.items() if n)
        point = (card.get("point") or {}).get("name") or "точка"
        orders.add_event(conn, card["id"], now, author, "point", "Приехало частично: %d шт из %d (%s), точка «%s». Остаток %d шт в пути — заказ №%d (%s). "
                         "Клиенту сообщение не отправлено: уйдёт, когда приедет остаток." % (got, total, gave, point, left, new, "; ".join(names_left)),
                         level="yellow")
        orders.add_event(conn, new, now, author, "field", "Остаток заказа №%s: %s. На точку приехало %d шт из %d." % (
            part._label(card), "; ".join(names_left), got, total))
        delivery.split_row(conn, card["id"], new, got, total, now, author)
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_partial_arrive", json.dumps(
            {"order": int(card["id"]), "rest": new, "came": {str(k): v for k, v in parts.items()}, "moved": {str(k): v for k, v in rest.items()},
             "point": card["point_id"]}, ensure_ascii=False)))
        order_sheet.enroll(conn, new, now)
    except orders.OrderError as err:
        if conn.in_transaction:
            conn.rollback()
        raise part.PartialError(str(err)) from None
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    conn.commit()
    return new
