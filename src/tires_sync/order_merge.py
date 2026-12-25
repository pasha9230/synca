"""«Объединить заказы» (the owner 2026-10-30; plan docs/runs/2026-10-30-order-merge): two and more orders of one point become one NEW order.

The tyres of a source are given as «Взять с ОТХ» gives them (oth_sale.take): the quantity of its position goes down to 0 (the row stays,
every link to it with it) and the new order gets a position of the same tyre at the source's purchase (purchase_manual: WebMIM never
rewrites it), with its line in order_merge_item; a source standing on «На ОТХ» gives them through order_item_oth too, so that all of
«с ОТХ» holds for them (the stock, the chain, «Б»). The new order has no WebMIM number of its own (one number on two orders breaks the
commands of the points and the reconciliation): a position's number is its source's, and a position of a placed source is never ordered
again (oth_sale.supplier_items). The sources go to «Отмена» («Объединён в заказ №N»), the revenue is the new order's sale, once.
A source with a sale or on a closed stage takes part «справочно»: nothing of it moves (its tyres are sold or gone), the new order shows it.
Nothing is sent: no rule wakes, the waiting tasks of the sources are skipped, every record of the merge is grey (no alert in the bell).
«Разъединить» gives it all back while the new order is not sold, not placed after the merge and its positions are as they came.
Orders to another city (order_intercity, the owner 2026-11-02) merge only with each other, to one city by one company, none sent yet."""
from __future__ import annotations

import json
from typing import Dict, List, Optional, Set

from . import orders

REASON = "другое: Объединён в заказ №%d"
UNDONE_REASON = "другое: Разъединён на заказы %s"
AUTHOR_COPY = "[№%s] %s"                  # a record of a source copied into the new order's history
_ACTIVE = "m.undone_at = ''"


class MergeError(orders.OrderError):
    pass


def _label(card: dict) -> str:
    """The number the point knows the order by (order_manager.label): WebMIM's, else the panel's."""
    return str(card.get("webmim_number") or card["id"])


def _ref(card: dict) -> bool:
    """A source «справочно»: sold, or on a closed stage — its tyres are sold, at the supplier or never were."""
    return bool(card["sale_ids"]) or card["stage"]["kind"] in ("won", "closed", "lost") or card["stage"]["code"] in (orders.RETURN_AGREE, orders.RETURN_GIVEN)


def _placed(conn, order_id) -> bool:
    row = conn.execute("SELECT webmim_number, webmim_id, supplier_number FROM order_card WHERE id = ?", (order_id,)).fetchone()
    return bool(row) and any(str(v or "").strip() for v in row)


def _ordered(conn, order_id, stage_id) -> bool:
    """The tyres of a source are ordered from the supplier already: it has a number, or it stood on «Заказ оформлен» or later at the merge
    (ordered by hand without a number, 4 Точки before 2026-10-29; review 2026-10-30: never ordered a second time)."""
    if _placed(conn, order_id):
        return True
    placed = orders._placed_stage(conn)
    try:
        stage = orders.get_stage(conn, stage_id)
    except orders.OrderError:
        return False
    return placed is not None and stage["kind"] == "open" and orders._needs_placed(stage, placed)


def into(conn, order_id) -> Optional[int]:
    """The new order an order was merged into (an active merge), or None."""
    row = conn.execute("SELECT m.into_order FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? AND " + _ACTIVE,
                       (order_id,)).fetchone()
    return row[0] if row else None


def moved_into(conn, order_id) -> Optional[int]:
    """The merged order the tyres of a source moved to (an active merge, the source not «справочно»), or None: the order a point's old number,
    a handed client and the funnel follow (этап 2)."""
    row = conn.execute("SELECT m.into_order FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? AND s.ref = 0 AND "
                       + _ACTIVE, (order_id,)).fetchone()
    return row[0] if row else None


def parts(conn, into_order) -> List[dict]:
    """The sources whose tyres moved into the merged order: [{order_id, number}] (the number the point knows), in the order picked."""
    found = _active(conn, into_order)
    if found is None:
        return []
    out = []
    for (order_id,) in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ? AND ref = 0 ORDER BY position", (found["id"],)).fetchall():
        row = conn.execute("SELECT webmim_number FROM order_card WHERE id = ?", (order_id,)).fetchone()
        out.append({"order_id": order_id, "number": str((row[0] if row else "") or order_id), "webmim": str((row[0] if row else "") or "")})
    return out


def first_created(conn) -> Dict[int, str]:
    """Merged order → the earliest creation of its sources whose tyres moved: the day the funnel counts it by (the lead 2026-10-30)."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT m.into_order, MIN(c.created_at) FROM order_merge m JOIN order_merge_source s ON s.merge_id = m.id JOIN order_card c ON c.id = s.order_id "
        "WHERE s.ref = 0 AND " + _ACTIVE + " GROUP BY m.into_order")}


def moved_sources(conn) -> Set[int]:
    """The sources of the active merges whose tyres moved: they are counted in their merged order (analytics.funnel)."""
    return {r[0] for r in conn.execute("SELECT s.order_id FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.ref = 0 AND "
                                       + _ACTIVE)}


def is_ref(conn, order_id) -> bool:
    """The order takes part in an active merge «справочно» (nothing of it moved)."""
    return conn.execute("SELECT 1 FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? AND s.ref = 1 AND "
                        + _ACTIVE, (order_id,)).fetchone() is not None


def _active(conn, into_order) -> Optional[dict]:
    row = conn.execute("SELECT id, at, author FROM order_merge m WHERE into_order = ? AND " + _ACTIVE, (into_order,)).fetchone()
    return None if row is None else {"id": row[0], "at": row[1], "author": row[2]}


def is_target(conn, order_id) -> bool:
    return _active(conn, order_id) is not None


def sources(conn, into_order) -> List[dict]:
    """The sources of the active merge into `into_order`: [{order_id, ref, label, stage}] in the order they were picked."""
    found = _active(conn, into_order)
    if found is None:
        return []
    out = []
    for order_id, ref in conn.execute("SELECT order_id, ref FROM order_merge_source WHERE merge_id = ? ORDER BY position", (found["id"],)).fetchall():
        try:
            card = orders.get_card(conn, order_id)
        except orders.OrderError:                                       # never: the bin refuses it (why_not_delete)
            continue
        out.append({"order_id": order_id, "ref": bool(ref), "label": _label(card), "stage": card["stage"]["name"], "sold": bool(card["sale_ids"])})
    return out


def items_of(conn, card_id) -> Dict[int, dict]:
    """The positions of the order given by the sources of its active merge (not those through «На ОТХ»: oth_sale shows them): item id →
    {from_order, from_item, qty, number (its source's WebMIM number), label, transfer, placed}."""
    out = {}
    for item_id, from_item, from_order, qty, stage_id in conn.execute(
            "SELECT i.item_id, i.from_item, i.from_order, i.qty, s.stage_id FROM order_merge_item i JOIN order_merge m ON m.id = i.merge_id "
            "JOIN order_merge_source s ON s.merge_id = i.merge_id AND s.order_id = i.from_order WHERE m.into_order = ? AND i.oth = 0 AND " + _ACTIVE,
            (card_id,)).fetchall():
        row = conn.execute("SELECT webmim_number, webmim_id, transfer_number, supplier_number FROM order_card WHERE id = ?", (from_order,)).fetchone()
        number, webmim_id, transfer, supplier = row if row else ("", "", "", "")
        out[item_id] = {"from_order": from_order, "from_item": from_item, "qty": qty, "number": number or webmim_id or "",
                        "label": str(number or from_order), "transfer": transfer or "", "placed": _ordered(conn, from_order, stage_id)}
    return out


def placed_ids(conn, card_id) -> Set[int]:
    """The positions of the order that came from a placed source: ordered under its number already, never asked of the supplier again."""
    return {i for i, row in items_of(conn, card_id).items() if row["placed"]}


def unordered(conn, card: dict) -> List[int]:
    """The positions of a merged order on «Заказ оформлен» or later that nobody ordered yet: they came from sources not placed, and the new order
    has no number of its own (the owner 2026-10-30: the card marks them and «Что делать сейчас» asks to order them; ordered once, the order has
    its number). [] for any other order, a deal of the point's stock, or before «Заказ оформлен»."""
    if not is_target(conn, card["id"]) or card.get("deal_kind") == "stock" or _placed(conn, card["id"]):
        return []
    placed = orders._placed_stage(conn)
    if placed is None or not orders._needs_placed(card["stage"], placed):
        return []
    from . import oth_sale
    return [i["id"] for i in oth_sale.supplier_items(conn, card) if int(i["qty"]) >= 1]


def told_placed(conn, card_id) -> bool:
    """A source of the active merge into the order reached «Заказ оформлен» (or was placed): its client and its point heard «заказ оформлен»
    already, so placing the merged order in WebMIM sends it to nobody again (order_placed.on_placed, the lead 2026-10-30)."""
    found = _active(conn, card_id)
    if found is None:
        return False
    for order_id, stage_id in conn.execute("SELECT order_id, stage_id FROM order_merge_source WHERE merge_id = ?", (found["id"],)).fetchall():
        if _ordered(conn, order_id, stage_id) or conn.execute(
                "SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'stage' AND text LIKE ? LIMIT 1",
                (order_id, "%→ «" + (orders._placed_stage(conn) or {}).get("name", "Заказ оформлен") + "»%")).fetchone():
            return True
    return False


def ever(conn, card_id) -> Set[int]:
    """The positions of the order a merge ever gave or took (also undone): their rows of the Google table follow the order (order_sheet)."""
    return {r[0] for r in conn.execute("SELECT from_item FROM order_merge_item WHERE from_order = ? UNION "
                                       "SELECT i.item_id FROM order_merge_item i JOIN order_merge m ON m.id = i.merge_id WHERE m.into_order = ?",
                                       (card_id, card_id))}


def handed(conn) -> Dict[int, int]:
    """New order → the order a point handed over (order_handoff) whose fee it pays (the owner 2026-10-30: once, if any source was handed): a source
    handed itself, or a source A whose client came from a handed order B on «На ОТХ» (oth_swap.fee_handed: A → B; oth-return-fixes: the fee of B
    is never lost in the merge). A source with its own sale has had its fee; a new order handed by itself needs none of a source."""
    from .oth_swap import fee_handed, handed_orders, swaps
    off, (_, moved) = set(swaps(conn)), fee_handed(conn)
    own = handed_orders(conn)                                          # a handoff or «Откуда клиент» = a point (ТЗ 92)
    out = {}
    for new, source in conn.execute(
            "SELECT m.into_order, s.order_id FROM order_merge m JOIN order_merge_source s ON s.merge_id = m.id "
            "JOIN order_card c ON c.id = s.order_id WHERE " + _ACTIVE + " AND c.sale_ids = '[]' "
            "AND m.into_order NOT IN (SELECT order_id FROM order_handoff UNION SELECT order_id FROM order_source_point) ORDER BY s.position").fetchall():
        if source in moved:                                           # the client of B came to this source: B's fee goes on
            out.setdefault(new, moved[source])
        elif source in own and source not in off:                     # a source whose client changed on «На ОТХ»: its fee is off (oth_swap)
            out.setdefault(new, source)
    return out


def why_not_delete(conn, order_id) -> Optional[str]:
    if is_target(conn, order_id):
        return "Это объединённый заказ: сначала разъедините его («Разъединить»), потом удаляйте."
    found = into(conn, order_id)
    if found:
        return "Заказ объединён в заказ №%d: сначала разъедините его, потом удаляйте." % found
    return None


# ---- the merge -----------------------------------------------------------------------------------------------------------------------

def _why_not_source(conn, card: dict) -> Optional[str]:
    from . import order_intercity, oth_sale, oth_storage
    label = _label(card)
    if oth_storage.is_record(conn, card["id"]):                         # the owner 2026-11-10: a record is taken whole, never merged
        return "Заказ №%s — запись хранения ОТХ: объединить её нельзя. Шины с ОТХ берутся кнопкой «Взять с ОТХ»." % label
    found = into(conn, card["id"])
    if found:
        return "Заказ №%s уже объединён в заказ №%d." % (label, found)
    if is_target(conn, card["id"]):
        return "Заказ №%s уже объединён из других: сначала разъедините его." % label
    if card["stage"]["code"] == orders.SHIPPED or (card["stage"]["code"] == "done" and order_intercity.was_shipped(conn, card)):
        return "Заказ №%s уже отправлен в другой город: объединить его нельзя." % label         # the owner 2026-11-02
    if card["stage"]["code"] in (orders.RETURN_AGREE, orders.RETURN_GIVEN):                     # the tyres go back to the supplier (the owner 2026-11-03)
        return "Заказ №%s на этапе «%s»: объединить его нельзя." % (label, card["stage"]["name"])
    if _ref(card):
        return None
    state = conn.execute("SELECT state FROM webmim_create WHERE order_id = ?", (card["id"],)).fetchone()
    if state and state[0] in ("running", "unknown"):
        return "Заказ №%s сейчас оформляется в WebMIM: дождитесь итога." % label
    if state and state[0] not in ("refused", "done"):                   # «partial»: part of it is not in WebMIM yet («Досоздать»)
        return "Заказ №%s оформлен в WebMIM не полностью: сначала досоздайте его." % label
    if state and state[0] == "done" and not _placed(conn, card["id"]):  # made by the button, its id cleared from the card: without a number
        return ("Заказ №%s оформлен в WebMIM кнопкой, а поля WebMIM в карточке очищены: впишите ID заказа WebMIM (блок «WebMIM») "
                "или подтвердите, что его там нет, затем объединяйте." % label)  # its tyres would look unordered and be bought again
    if card["stage"]["code"] == "oth":
        if conn.execute("SELECT 1 FROM oth_return_plan WHERE order_id = ?", (card["id"],)).fetchone():
            return "По заказу №%s согласован возврат поставщику: объединить его нельзя." % label
        if conn.execute("SELECT 1 FROM oth_return WHERE order_id = ? AND qty > 0", (card["id"],)).fetchone():
            return "Часть шин заказа №%s отмечена возвращённой поставщику: объединить его нельзя." % label
    elif oth_sale.holds(conn, card["id"]):
        return "В заказе №%s шины с ОТХ: такой заказ не объединяется (переведите его на «На ОТХ» или верните шины)." % label
    if oth_sale.gives(conn, card["id"]):
        return "Шины заказа №%s взяты с ОТХ в другой заказ: такой заказ не объединяется." % label
    return None


def _items_in(conn, source: dict, new: int, merge_id: int, now: str, author: str) -> None:
    """The tyres of a source go to the new order (see the module)."""
    oth = source["stage"]["code"] == "oth"
    placed = _ordered(conn, source["id"], source["stage_id"])          # its tyres are ordered: their purchase is that order's
    for item in source["items"]:
        pieces = int(item["qty"])
        if pieces < 1:
            continue
        if conn.execute("UPDATE order_item SET qty = 0 WHERE id = ? AND order_id = ? AND qty = ?", (item["id"], source["id"], pieces)).rowcount != 1:
            raise MergeError("Позиции заказа №%s только что изменили: ничего не объединено. Обновите страницу." % _label(source))
        cur = conn.execute(
            "INSERT INTO order_item (order_id, goods_id, code, name, brand_key, season, diameter, territory, qty, supplier_price, sale_unit, terms, "
            "fee_pct, promo_pct, purchase_manual, sale_mark) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new, item["goods_id"], item["code"], item["name"], item["brand_key"], item["season"], item["diameter"], item["territory"], pieces,
             float(item["supplier_price"]), float(item["sale_unit"]), json.dumps(item["terms"] or {}, ensure_ascii=False), float(item["fee_pct"]),
             float(item["promo_pct"]), max(int(item["purchase_manual"] or 0), 1) if oth or placed or item["purchase_manual"] else 0,
             int(item.get("sale_mark") or 0)))     # «Распродажа» goes with the tyre (2026-12-25)     # not ordered yet: WebMIM gives its purchase; a hand one (2) stays hand
        conn.execute("INSERT INTO order_merge_item (item_id, merge_id, from_item, from_order, qty, oth) VALUES (?,?,?,?,?,?)",
                     (cur.lastrowid, merge_id, item["id"], source["id"], pieces, 1 if oth else 0))
        _carry_hand(conn, item["id"], cur.lastrowid, new, oth or placed, now, author)
        if oth:                                                         # «с ОТХ» as a take: the stock, the chain, «Б» of the table
            conn.execute("INSERT INTO order_item_oth (item_id, order_id, from_item, from_order, qty, at, author) VALUES (?,?,?,?,?,?,?)",
                         (cur.lastrowid, new, item["id"], source["id"], pieces, now, author))


def _carry_hand(conn, from_item: int, item_id: int, new: int, kept: bool, now: str, author: str) -> None:
    """A purchase typed by hand in the source goes on hand in the new order, and «Вернуть автоматическую» stays (the review of #277): the
    purchase it replaced is written as the start of the new position's hand run (an audit «merge», orders._hand_start). Going back gives
    that purchase and the mark 1 when the tyres are ordered or «с ОТХ» (kept from the source: WebMIM keeps off it, as a take from ОТХ),
    else the source's own mark (not ordered yet: WebMIM gives its purchase, as for any merged position)."""
    was = orders._money_item(conn, from_item)
    if int(was["purchase_manual"] or 0) != orders.HAND:
        return
    auto = orders.auto_purchase(conn, from_item)
    if auto is None:                                                    # nothing to go back to in the source either
        return
    mark = 1 if kept else orders._back_mark(conn, was, from_item)
    orders._purchase_audit(conn, now, author, new, item_id, auto, round(float(was["supplier_price"] or 0), 2), "merge", mark)


def _moved(conn, table: str, column_filter: str, source_id: int, new: int) -> List[int]:
    ids = [r[0] for r in conn.execute("SELECT id FROM %s WHERE order_id = ?%s ORDER BY id" % (table, column_filter), (source_id,))]
    if ids:
        conn.execute("UPDATE %s SET order_id = ? WHERE id IN (%s)" % (table, ",".join("?" * len(ids))), [new] + ids)
    return ids


def _copy_history(conn, source: dict, new: int, logins: Set[str]) -> None:
    """Into the new order's history: the creation of the source, the notes of people and their changes of the fields, its comment and its
    transfer. Grey and of their own kind: no alert, no «Заказ оформлен» read from a copy, no words of a client (orders.client_words)."""
    label = _label(source)
    for at, who, kind, text in conn.execute("SELECT at, author, kind, text FROM order_event WHERE order_id = ? ORDER BY id", (source["id"],)).fetchall():
        if kind in ("created", "note") or (kind == "field" and who in logins):
            orders.add_event(conn, new, at, who, "merge", AUTHOR_COPY % (label, text), level="grey")
    if source["comment"]:
        orders.add_event(conn, new, source["updated_at"] or source["created_at"], source["created_by"], "merge",
                         AUTHOR_COPY % (label, "Комментарий заказа: %s" % source["comment"]), level="grey")
    if source["transfer_number"]:
        orders.add_event(conn, new, source["updated_at"] or source["created_at"], source["created_by"], "merge",
                         AUTHOR_COPY % (label, "Перемещение: %s" % source["transfer_number"]), level="grey")


def _begin(conn) -> None:
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                                     # the check and the change under one write lock (two tabs, a sale meanwhile)


def _carry_reserve(conn, held: List[dict], new: int, now: str) -> None:
    """The reservation of a source goes on in the new order: the point asked and the client told in that stay are not asked and told again
    today (order_reserve keys them by the order and its arrival at the point; the new order arrived «now»)."""
    import re
    from . import order_reserve
    stay = re.sub(r"\D", "", now)
    for card in held:
        asked = conn.execute("SELECT value FROM app_state WHERE key = ?",
                             (order_reserve.ASK_KEY % (card["id"], re.sub(r"\D", "", card["entered_at"] or "")),)).fetchone()
        if asked:
            conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (order_reserve.ASK_KEY % (new, stay), asked[0]))
        if order_reserve._done(conn, card["id"], "[резерв:клиенту:%s]" % (card["entered_at"] or "")):
            orders.add_event(conn, new, now, "система", "reserve", "Клиенту уже сообщено о сроке резерва в заказе №%s [резерв:клиенту:%s]" % (
                _label(card), now), level="grey")


def _client_of(conn, order_id) -> Optional[int]:
    row = (conn.execute("SELECT client_id FROM client_order WHERE order_id = ?", (order_id,)).fetchone()
           or conn.execute("SELECT client_id FROM order_oth_client WHERE order_id = ?", (order_id,)).fetchone())     # unlinked on «На ОТХ»
    return row[0] if row else None


def check(conn, ids, stage_id) -> dict:
    """What a merge of `ids` would do: {cards, moving, ref, stage, point_id}; MergeError says why it cannot."""
    ids = list(dict.fromkeys(int(i) for i in ids))
    if len(ids) < 2:
        raise MergeError("Выберите хотя бы два заказа.")
    cards = [orders.get_card(conn, i) for i in ids]
    stage = orders.get_stage(conn, stage_id)
    if stage["kind"] != "open" or stage["code"] in orders.RETURN_STAGES:
        raise MergeError("Новый заказ ставится на открытый этап (не «%s» и не «%s»)." % (orders.stage_name(conn, "oth"), orders.stage_name(conn, orders.RETURN_GIVEN)))
    places = {c["point_id"] for c in cards if c["point_id"]}
    if len(places) > 1:
        raise MergeError("Объединять можно только заказы одной точки.")
    for card in cards:
        why = _why_not_source(conn, card)
        if why:
            raise MergeError(why)
    moving = [c for c in cards if not _ref(c)]
    if not moving:
        raise MergeError("Нечего объединять: все выбранные заказы закрыты или с продажей — их шины не переходят.")
    if len({c["deal_kind"] for c in moving}) > 1:
        raise MergeError("Сделки «Из наличия точки» объединяются только с такими же.")
    _why_not_intercity(moving)
    return {"cards": cards, "moving": moving, "ref": [c for c in cards if _ref(c)], "stage": stage, "point_id": places.pop() if places else None}


def _why_not_intercity(cards: List[dict]) -> None:
    """«Доставка в другой город» (the owner 2026-11-02): such orders merge only with each other and only to the same city by the same
    transport company; an order to another city and an ordinary one never. Of the sources whose tyres move: one «справочно» ships nothing."""
    from . import order_intercity
    marks = [order_intercity.on(c) for c in cards]
    if any(marks) and not all(marks):
        raise MergeError("Заказ в другой город и обычный заказ объединить нельзя: %s — в другой город, %s — обычный." % (
            ", ".join("№%s" % _label(c) for c, m in zip(cards, marks) if m), ", ".join("№%s" % _label(c) for c, m in zip(cards, marks) if not m)))
    if all(marks) and len({(c["intercity"]["city"].casefold(), c["intercity"]["carrier"]) for c in cards}) > 1:
        raise MergeError("Заказы в другой город объединяются, только если у них один город и одна ТК: %s." % "; ".join(
            "№%s — %s, %s" % (_label(c), c["intercity"]["city"] or "город не указан", c["intercity"]["carrier"] or "ТК не указана") for c in cards))


def _carry_intercity(conn, cards: List[dict], new: int, now: str, author: str) -> None:
    """The new order of orders to another city is one too (the owner 2026-11-02): their city and company, the track number of the only one or
    of the first that has it (another one is written into the journal), copies of the labels of all of them — of the sources whose tyres
    move (`cards`): a source «справочно» keeps its own shipment. The sources keep their own mark, fields and labels: «Разъединить» leaves
    them as they were."""
    first = cards[0]["intercity"]
    tracks = [(c, c["intercity"]["track"]) for c in cards if c["intercity"]["track"]]
    track = tracks[0][1] if tracks else ""
    conn.execute("INSERT INTO order_intercity (order_id, enabled, city, carrier, track, updated_at, updated_by) VALUES (?,1,?,?,?,?,?)",
                 (new, first["city"], first["carrier"], track, now, author))
    copied = 0
    for card in cards:
        for name, size, data, at, who in conn.execute("SELECT name, size, data, uploaded_at, uploaded_by FROM order_label WHERE order_id = ? ORDER BY id",
                                                      (card["id"],)).fetchall():
            conn.execute("INSERT INTO order_label (order_id, name, size, data, uploaded_at, uploaded_by) VALUES (?,?,?,?,?,?)",
                         (new, name, size, data, at, who))
            copied += 1
    orders.add_event(conn, new, now, author, "field", "Доставка в другой город: да — %s, ТК %s%s; этикеток из заказов: %d" % (
        first["city"] or "город не указан", first["carrier"] or "не указана", ", трек-номер %s" % track if track else "", copied), level="grey")
    for card, other in tracks[1:]:
        if other != track:
            orders.add_event(conn, new, now, author, "field", "Трек-номер заказа №%s: %s — не перенесён, в заказе трек-номер %s (заказа №%s)" % (
                _label(card), other, track, _label(tracks[0][0])), level="grey")


def merge(conn, ids, stage_id, now: str, author: str, client_from=None, client_name: str = "", client_phone: str = "") -> int:
    """The merge (see the module), one transaction. The client: of the order `client_from` (one of `ids`), else the one typed. The date and
    the time of the delivery, the transfer and the main chat: of the chosen client's order (the owner 2026-10-30), else of the first source
    whose tyres move. Returns the new order."""
    _begin(conn)
    try:
        plan = check(conn, ids, stage_id)                               # inside the write lock: nobody changes them between the check and the merge
        cards, moving, stage = plan["cards"], plan["moving"], plan["stage"]
        if client_from not in (None, ""):
            chosen = next((c for c in cards if c["id"] == int(client_from)), None)
            if chosen is None:
                raise MergeError("Клиента выбирают из объединяемых заказов или вписывают нового.")
            name, phone, client = chosen["client_name"], chosen["client_phone"], _client_of(conn, chosen["id"])
            base = chosen if not _ref(chosen) else moving[0]
        else:
            chosen, name, phone, client, base = None, client_name, client_phone, None, moving[0]
        start = conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_event").fetchone()[0]
        logins = {r[0] for r in conn.execute("SELECT login FROM panel_user")}
        fields = {"client_name": name, "point_id": plan["point_id"], "delivery_date": base["delivery_date"], "delivery_time": base["delivery_time"],
                  "transfer_number": base["transfer_number"], "deal_kind": base["deal_kind"],
                  "source": base["source"] if base["source"] in orders.SOURCES else "",      # an old value is never refused
                  "responsible": orders.inherit_responsible(conn, orders._row(conn, base["id"])["responsible"], author)}       # the source's own, not «created_by» in its place
        new = orders.create_card(conn, fields, now, author, require_contact=False, commit=False, stage=stage)   # no rule, no message
        from . import order_intercity
        intercity = order_intercity.on(moving[0])                       # all of them or none (check)
        if intercity:
            _carry_intercity(conn, moving, new, now, author)             # before the reservation: such an order has none
        merge_id = conn.execute("INSERT INTO order_merge (into_order, at, author) VALUES (?,?,?)", (new, now, author)).lastrowid
        cancel = orders.role_stage(conn, "cancel", pipeline_id=stage["pipeline_id"] if stage else None)
        if cancel is None:
            raise MergeError("В воронке нет этапа «Отмена»: объединить нельзя.")
        chats_of = {}
        for position, card in enumerate(cards):
            ref = _ref(card)
            saved = {"chats": [], "calls": [], "callbacks": []}
            if not ref:
                _items_in(conn, card, new, merge_id, now, author)
                if not orders.move_card(conn, card["id"], (orders.role_stage(conn, "cancel", card) or cancel)["id"], now, author,   # its own funnel's
                                        changes={"cancel_reason": REASON % new}, fire_rules=False,
                                        journal=False, commit=False):
                    raise MergeError("Заказ №%s только что изменили: ничего не объединено. Обновите страницу." % _label(card))
                conn.execute("UPDATE order_task SET status = 'skipped', result = 'заказ объединён', done_at = ? WHERE order_id = ? "
                             "AND status IN ('pending', 'error')", (now, card["id"]))          # a cancelled order waits for nothing
                saved = {"chats": _moved(conn, "avito_chat", "", card["id"], new), "calls": _moved(conn, "avito_call", "", card["id"], new),
                         "callbacks": _moved(conn, "callback_task", " AND done_at IS NULL AND cancelled_at IS NULL", card["id"], new)}
                chats_of[card["id"]] = saved["chats"]
                orders.add_event(conn, card["id"], now, author, "merge", "Объединён в заказ №%d: шины, чаты и звонки — там." % new, level="grey")
            else:
                orders.add_event(conn, card["id"], now, author, "merge", "Включён в объединённый заказ №%d справочно: шины и продажа остаются здесь." % new,
                                 level="grey")
            conn.execute("INSERT INTO order_merge_source (merge_id, order_id, position, ref, stage_id, entered_at, cancel_reason, reserve_until, chats, "
                         "calls, callbacks) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (merge_id, card["id"], position, 1 if ref else 0, card["stage_id"], card["entered_at"], card["cancel_reason"], card["reserve_until"],
                          json.dumps(saved["chats"]), json.dumps(saved["calls"]), json.dumps(saved["callbacks"])))
            _copy_history(conn, card, new, logins)
        from . import point_arrival                                     # made on «На точке»: its arrival holds the tyres moved in, from the
        point_arrival.merged(conn, new, [c["id"] for c in cards if not _ref(c)])     # earliest arrival of the sources (review 2026-11-26)
        main = (chosen if chosen is not None and chosen["id"] in chats_of else base)["avito_chat"]      # the chats moved with the tyres
        orders.update_card(conn, new, {"client_phone": phone, "avito_chat": main}, now, author, commit=False, link_client=False)
        busy = orders.open_order_conflict(conn, phone, plan["point_id"], besides=new)       # the sources are cancelled already
        if busy is not None:
            raise MergeError("У клиента с телефоном %s уже есть открытый заказ №%d: добавьте его в объединение или выберите другого клиента."
                             % (phone, busy["id"]))
        conn.execute("DELETE FROM client_order WHERE order_id = ?", (new,))
        if client is not None:
            conn.execute("INSERT INTO client_order (order_id, client_id, how, at) VALUES (?, ?, 'manual', ?)", (new, client, now))
        else:
            orders._attach_client(conn, new, now, author)
        if stage["code"] == "at_point":
            ahead = [c["reserve_until"] for c in moving if c["stage"]["code"] == "at_point" and c["reserve_until"] >= now[:10] and not intercity]
            if ahead:
                conn.execute("UPDATE order_card SET reserve_until = ? WHERE id = ?", (max(ahead), new))
                _carry_reserve(conn, [c for c in moving if c["stage"]["code"] == "at_point" and c["reserve_until"] == max(ahead)], new, now)
            else:
                orders._start_reserve(conn, orders.get_card(conn, new), now, author)
        card = orders.get_card(conn, new)
        placed = orders._placed_stage(conn)
        gaps = orders.missing_for(card, stage, placed)
        if gaps:
            raise MergeError("Чтобы поставить новый заказ на «%s», не хватает: %s." % (stage["name"], ", ".join(gaps)))
        lacking = unordered(conn, card)                                 # placed or later with tyres not ordered: marked, ordered from the card
        if lacking:                                                     # (the owner 2026-10-30), nothing is sent
            orders.add_event(conn, new, now, author, "merge", "Не заказано у поставщика: %d поз. — закажите из карточки («Заказ поставщику»)."
                             % len(lacking), level="grey")
        if orders._needs_placed(stage, placed):
            from . import order_sheet
            order_sheet.enroll(conn, new, now)                          # its rows go to the Google table, the sources' rows stay
        orders.add_event(conn, new, now, author, "merge", "Создан объединением заказов %s. Ничего не отправлено." % ", ".join(
            "№%s%s" % (_label(c), " (справочно)" if _ref(c) else "") for c in cards), level="grey")
        from . import order_chain
        order_chain.join(conn, [new] + [c["id"] for c in cards], now, author)     # one branch of the client's orders (the owner 2026-11-20)
        conn.execute("UPDATE order_event SET level = 'grey' WHERE id > ? AND order_id IN (%s)" % ",".join("?" * (len(cards) + 1)),
                     [start, new] + [c["id"] for c in cards])            # «Этап», «Заказ создан», «Резерв»: no alert in the bell
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_merge", json.dumps(
            {"merge": merge_id, "into": new, "orders": [c["id"] for c in cards], "ref": [c["id"] for c in plan["ref"]]}, ensure_ascii=False)))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return new


# ---- «Разъединить» ---------------------------------------------------------------------------------------------------------------------

def _paid_why(conn, into_order, card: dict) -> Optional[str]:
    """The client's money written on the merged order itself (the owner 2026-12-22): «Разъединить» waits until the office moves it by hand to
    the order it belongs to — after it the order goes to «Отмена» and its money would count a second time (ДДС, «Вернуть клиенту»).
    Nothing is moved by itself. None: no money on it. The prepayment first: its own row of «Получено на карту» (receipt_id) goes away
    with its tick (order_prepay._drop_receipt) — moved to another order first, it would be deleted there."""
    from . import order_prepay
    oid = int(into_order)
    if card.get("prepay") or float(card.get("prepay_amount") or 0) >= order_prepay.CENT or order_prepay.get(conn, oid)["way"]:
        return ("На этом заказе отмечена предоплата. Сначала перенесите оплату на нужный заказ: в карточке этого заказа снимите галочку "
                "«Предоплата» (её запись «Получено на карту», если есть, удалится сама) и отметьте предоплату в нужном заказе. "
                "Потом разъединяйте.")
    if conn.execute("SELECT 1 FROM finance_card_receipt WHERE order_id = ? AND deleted_at = '' LIMIT 1", (oid,)).fetchone():
        return ("На этом заказе записан перевод «Получено на карту». Сначала перенесите оплату на нужный заказ: «Финансы → Деньги» → "
                "«Получено на карту», в записи поменяйте номер заказа. Потом разъединяйте.")
    if conn.execute("SELECT 1 FROM b2b_money WHERE order_id = ? AND undone_at = '' LIMIT 1", (oid,)).fetchone():
        return ("На этом заказе записана оплата B2B-клиента. Сначала отмените её в карточке B2B-клиента (деньги клиента → «Отменить оплату») "
                "и запишите на нужный заказ. Потом разъединяйте.")
    if conn.execute("SELECT 1 FROM money_handover_cash c JOIN money_handover h ON h.id = c.handover_id WHERE c.order_id = ? "
                    "AND h.deleted_at = '' LIMIT 1", (oid,)).fetchone():     # a point's cash prepayment handed over while it was here
        return ("Наличную предоплату по этому заказу точка уже сдала в кассу. Сначала отмените это «Сдал в кассу» («Финансы → Деньги»), "
                "разъедините заказ и отметьте сдачу заново.")
    return None


def why_not_unmerge(conn, into_order) -> Optional[str]:
    found = _active(conn, into_order)
    if found is None:
        return "Этот заказ не объединённый (или уже разъединён)."
    card = orders.get_card(conn, into_order)
    if card["sale_ids"]:
        return "По заказу записана продажа: сначала сторнируйте её, потом разъединяйте."
    if card["stage"]["kind"] in ("won", "closed") or card["stage"]["code"] in (orders.RETURN_AGREE, orders.RETURN_GIVEN):
        return "Заказ на этапе «%s»: разъединить нельзя." % card["stage"]["name"]
    if card["stage"]["code"] == "oth" or conn.execute(                  # the new client refused: its tyres became our stock, maybe given back
            "SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'field' AND (text LIKE ? OR text = ?) AND at >= ? LIMIT 1",
            (into_order,) + orders.OTH_MARKS + (found["at"],)).fetchone() or conn.execute(
            "SELECT 1 FROM oth_return WHERE order_id = ? AND qty > 0", (into_order,)).fetchone():
        return "Заказ после объединения был на «На ОТХ»: его шины стали складом ОТХ, разъединить нельзя."
    mine = [int(into_order)] + [r[0] for r in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ?", (found["id"],))]
    if conn.execute("SELECT 1 FROM money_refund WHERE deleted_at = '' AND order_id IN (%s) LIMIT 1" % ",".join("?" * len(mine)), mine).fetchone():
        return "По заказу отмечено «Вернули клиенту»: сначала отмените эту отметку («Финансы → Деньги»), потом разъединяйте."
    paid = _paid_why(conn, into_order, card)
    if paid:
        return paid
    state = conn.execute("SELECT state FROM webmim_create WHERE order_id = ?", (into_order,)).fetchone()
    if _placed(conn, into_order) or (state and state[0] != "refused"):
        return "Заказ уже оформлен в WebMIM или 4 Точках после объединения: разъединить нельзя."
    for item_id, from_item, from_order, qty, oth in conn.execute(
            "SELECT item_id, from_item, from_order, qty, oth FROM order_merge_item WHERE merge_id = ?", (found["id"],)).fetchall():
        row = conn.execute("SELECT qty FROM order_item WHERE id = ? AND order_id = ?", (item_id, into_order)).fetchone()
        given_on = conn.execute("SELECT 1 FROM order_item_oth WHERE from_item = ? AND undone_at = ''", (item_id,)).fetchone()
        link = conn.execute("SELECT 1 FROM order_item_oth WHERE item_id = ? AND undone_at = ''", (item_id,)).fetchone()
        home = conn.execute("SELECT qty FROM order_item WHERE id = ? AND order_id = ?", (from_item, from_order)).fetchone()     # where they go back
        if row is None or int(row[0]) != int(qty) or given_on or (oth and not link) or home is None or int(home[0]) != 0:
            return "Позиции, пришедшие из заказов, изменили (количество, удаление или передача дальше): верните как было, чтобы разъединить."
    cancel = {s["id"] for s in orders.all_stages(conn) if s["code"] == "cancel"}       # «Отмена» of any funnel (2026-12-01)
    for order_id, in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ? AND ref = 0", (found["id"],)).fetchall():
        row = conn.execute("SELECT stage_id, cancel_reason, webmim_number FROM order_card WHERE id = ?", (order_id,)).fetchone()
        if row is None or row[0] not in cancel or row[1] != REASON % into_order:
            return "Заказ №%s после объединения сняли с «Отмены» или изменили: разъединить нельзя." % ((row[2] if row else "") or order_id)
    return None


def unmerge(conn, into_order, now: str, author: str) -> List[int]:
    """«Разъединить» (see the module), one transaction. Returns the sources given back. MergeError says why it cannot."""
    _begin(conn)
    try:
        why = why_not_unmerge(conn, into_order)                         # inside the write lock: a sale or a WebMIM order meanwhile counts
        if why:
            raise MergeError(why)
        found = _active(conn, into_order)
        from . import point_arrival
        mine = [int(into_order)] + [r[0] for r in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ?", (found["id"],))]
        kept = point_arrival.frozen(conn, mine)                         # a fee of a closed period never changes (2026-12-04)
        start = conn.execute("SELECT COALESCE(MAX(id), 0) FROM order_event").fetchone()[0]
        stages = {s["id"]: s for s in orders.all_stages(conn)}
        cancels = [sid for sid, s in stages.items() if s["code"] == "cancel"]      # «Отмена» of any funnel (2026-12-01)
        if conn.execute("UPDATE order_merge SET undone_at = ?, undone_by = ? WHERE id = ? AND undone_at = ''", (now, author, found["id"])).rowcount != 1:
            raise MergeError("Заказ только что разъединили в другой вкладке. Обновите страницу.")
        for item_id, from_item, qty, oth in conn.execute("SELECT item_id, from_item, qty, oth FROM order_merge_item WHERE merge_id = ?",
                                                         (found["id"],)).fetchall():
            if conn.execute("UPDATE order_item SET qty = 0 WHERE id = ? AND qty = ?", (item_id, qty)).rowcount != 1:
                raise MergeError("Позиции только что изменили: ничего не разъединено. Обновите страницу.")
            if conn.execute("UPDATE order_item SET qty = ? WHERE id = ? AND qty = 0", (qty, from_item)).rowcount != 1:
                raise MergeError("Позицию исходного заказа только что изменили: ничего не разъединено. Обновите страницу.")
            if oth:
                conn.execute("UPDATE order_item_oth SET undone_at = ? WHERE item_id = ? AND undone_at = ''", (now, item_id))
        back, labels = [], []
        for order_id, ref, stage_id, entered_at, reason, reserve, chats, calls, callbacks in conn.execute(
                "SELECT order_id, ref, stage_id, entered_at, cancel_reason, reserve_until, chats, calls, callbacks FROM order_merge_source "
                "WHERE merge_id = ? ORDER BY position", (found["id"],)).fetchall():
            card = orders.get_card(conn, order_id)
            labels.append("№%s" % _label(card))
            if ref:
                orders.add_event(conn, order_id, now, author, "merge", "Разъединено: заказ больше не входит в заказ №%d." % into_order, level="grey")
                continue
            if conn.execute("UPDATE order_card SET stage_id = ?, entered_at = ?, cancel_reason = ?, reserve_until = ?, updated_at = ? "
                            "WHERE id = ? AND stage_id IN (%s)" % ",".join("?" * len(cancels)),
                            [stage_id, entered_at, reason, reserve, now, order_id] + cancels).rowcount != 1:
                raise MergeError("Заказ №%s только что изменили: ничего не разъединено. Обновите страницу." % _label(card))
            from . import point_arrival                                 # back on its stage: on the point again, its day of the fee goes
            point_arrival.back_from_merge(conn, order_id, stages.get(stage_id, {}).get("code", ""), stages.get(stage_id, {}).get("kind", ""))
            for table, ids in (("avito_chat", chats), ("avito_call", calls), ("callback_task", callbacks)):
                ids = json.loads(ids or "[]")
                if ids:
                    conn.execute("UPDATE %s SET order_id = ? WHERE order_id = ? AND id IN (%s)" % (table, ",".join("?" * len(ids))),
                                 [order_id, into_order] + ids)
            orders.add_event(conn, order_id, now, author, "merge", "Разъединено: заказ снова на этапе «%s», шины вернулись из заказа №%d." % (
                stages.get(stage_id, {}).get("name", ""), into_order), level="grey")
            back.append(order_id)
        left = conn.execute("SELECT COUNT(*) FROM order_item WHERE order_id = ? AND qty >= 1", (into_order,)).fetchone()[0]
        from . import point_arrival
        point_arrival.recount(conn, into_order)                         # the tyres went back: its arrival holds what is left, or none (review 2026-11-26)
        card = orders.get_card(conn, into_order)
        if not left and card["stage"]["kind"] == "open":                # only what came: the new order is closed; with its own positions it stays
            if not orders.move_card(conn, into_order, orders.role_stage(conn, "cancel", card)["id"], now, author,
                                    changes={"cancel_reason": (UNDONE_REASON % ", ".join(labels))[:300]},
                                    fire_rules=False, journal=False, commit=False):
                raise MergeError("Заказ только что изменили: ничего не разъединено. Обновите страницу.")
        closed = point_arrival.frozen_changed(conn, kept, now[:10]) if kept else None
        if closed:
            raise MergeError(closed)
        orders.add_event(conn, into_order, now, author, "merge", "Разъединён на заказы %s. Ничего не отправлено." % ", ".join(labels), level="grey")
        mine = [int(into_order)] + [r[0] for r in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ?", (found["id"],))]
        conn.execute("UPDATE order_event SET level = 'grey' WHERE id > ? AND order_id IN (%s)" % ",".join("?" * len(mine)), [start] + mine)
        conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, "order_unmerge", json.dumps(
            {"merge": found["id"], "into": int(into_order), "orders": back}, ensure_ascii=False)))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return back
