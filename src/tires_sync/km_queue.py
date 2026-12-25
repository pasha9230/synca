"""«Заказы → Списание КМ» (the owner 2026-12-07, stage 1 of plans km): what waits for the write-off of the marking codes and what is not sold.

«К списанию» is counted, never stored: every order on a stage of the role «Выполнено» / «Отправлен в ТК» since FROM_DAY with a № MIM and
an empty «Списание» (codes_written_off_at), not a record of storage of «На ОТХ» (km_mark.markable), not taken out by hand (km_skip, with a reason in the order's
journal). An order sold from «На ОТХ» is there as any sold order; when its row of the Google sheet is the client's order's (a sale by the
point, km_mark.sheet_rows) the mark goes to both.
«Не реализовано» — the tyres MIM must not write off: on «На ОТХ», «Согласование возврата», «На возврат», «Вернули поставщику» (RETURNED_DAYS),
and «Отмена» after the
tyres came (order_sheet.tyres_came) of an order that is no record, was not split to a record, nor gave its tyres to another order.
«Ожидаемый бонус ₽» (bonus, the owner 2026-12-07): as «Условие ₽» of the Google sheet on the day of the order, ЁЖ never; 0 or no term:
«нет бонуса», never a made-up 0."""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from . import km_mark, order_sheet, orders, oth_storage
from .orders import OrderError, add_event

OLD_DAYS = 14
FROM_DAY = "2026-11-01"     # the queue: sold (entered «Выполнено» / «Отправлен в ТК») from this day on. An assumption (the review 2026-12-07):
                            # the owner said the orders before 01.11 may be missing from the panel and their codes were checked by the sheet.
                            # A constant, not a setting.
RETURNED_DAYS = 60          # «Вернули поставщику» is final: shown 60 days after the return (entered_at), then no more
WON = km_mark.WON
RETURNED = "return"         # «Вернули поставщику» (orders.DEFAULT_STAGES); orders.RETURN_GIVEN is «На возврат»: the tyres still at the point
UNREAL = ("oth", orders.RETURN_AGREE, orders.RETURN_GIVEN, RETURNED, "cancel_came")
UNREAL_NAMES = {"cancel_came": "Отмена после приезда"}
NEXT = {"oth": "продадут → сам уйдёт в «К списанию»", orders.RETURN_AGREE: "вернут → «вернули поставщику»",
        orders.RETURN_GIVEN: "отдадут поставщику → «вернули поставщику»",
        RETURNED: "виден %d дней после возврата, потом уходит из списка" % RETURNED_DAYS,
        "cancel_came": "шины приезжали: проверьте, где они (ОТХ или возврат)"}
SKIP_EVENT = "Убран из очереди «Списание КМ»: %s"
UNSKIP_EVENT = "Возвращён в очередь «Списание КМ»"
REASON_MAX = 200
BONUS_HEAD = "Ожидаемый бонус ₽"
_TAKEN = oth_storage.BACK_REASON.split("№")[0]                      # «другое: Возвращено в заказ №…»
_GIVEN = "другое: Шины переданы в заказ"                             # oth_sale.TAKEN_REASON: the tyres went to another order


def _day(stamp: str) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).date()
    except (TypeError, ValueError):
        return None


def bonus(conn, card: dict, terms=None, pricing=None) -> dict:
    """«Бонус (условие бренда) ₽» of the order (the owner 2026-12-07): Сумма MIM of a position × «Поставщик %» / 100 of the term of
    «Условия расчёта» in force on the day of the order for its brand, season and size — the same choice and the same Сумма MIM as
    «Условие ₽» of the Google sheet (order_sheet._profits: calc_terms.pick with the pricing, calc_terms.order_day). Only a bonus brand
    (calc_terms.kind_of == BONUS on that day) with a «Поставщик %» given; ЁЖ never. Else the position has no bonus: no term holds (a size no
    row covers), the % is 0, or the brand is «скидка в цене MIM». {"sum": ₽ of the positions with a bonus (None: none has one),
    "without": positions with no bonus, "why": {reason: positions}}."""
    from . import calc_terms
    terms = calc_terms.list_terms(conn) if terms is None else terms
    pricing = calc_terms.pricing_of(conn) if pricing is None else pricing
    day = calc_terms.order_day(conn, card)
    total, known, why = 0.0, False, {}
    for item in card["items"]:
        qty, buy = int(item["qty"]), round(float(item["supplier_price"]), 2)
        if qty < 1:
            continue
        from .supplier_sale import is_hand, is_marked, purchase_of    # a supplier's sale: no bonus of the brand (the owner 2026-12-10)
        clearance = purchase_of(pricing, item.get("goods_id"), day, buy, is_hand(item), is_marked(item))[1]
        term = calc_terms.pick(terms, item.get("brand_key") or "", item.get("season") or "", item.get("diameter"), day, pricing) if buy > 0 else None
        reason = ("нет закупки" if buy <= 0 else "распродажа поставщика: без бонуса" if clearance else "нет условия" if term is None or term.get("general") else
                  "скидка в цене MIM" if term["kind"] != calc_terms.BONUS else "«Поставщик %» пуст" if not term["supplier_counted"] else "")
        if reason:
            why[reason] = why.get(reason, 0) + 1
            continue
        total, known = total + round(round(buy * qty, 2) * term["supplier_counted"] / 100.0, 2), True
    return {"sum": round(total, 2) if known else None, "without": sum(why.values()), "why": why}


def _lines(conn, ids: List[int], today: date, migrated: Optional[Dict[int, str]] = None) -> Dict[int, dict]:
    """The lines of the orders, light: one query of the orders, one of their positions (no get_card), the day of the stage as the card shows
    it (orders.stage_since: order_oth.migrated_since read once)."""
    if migrated is None:
        from . import order_oth
        migrated = order_oth.migrated_since(conn)
    out: Dict[int, dict] = {}
    for part in range(0, len(ids), 500):
        chunk = ids[part:part + 500]
        marks = ",".join("?" * len(chunk))
        for card_id, number, point_id, point, stage, code, entered, webmim_id, created in conn.execute(
                "SELECT c.id, c.webmim_number, c.point_id, COALESCE(p.name, ''), COALESCE(s.name, ''), COALESCE(s.code, ''), c.entered_at,"
                " c.webmim_id, c.created_at"
                " FROM order_card c LEFT JOIN order_stage s ON s.id = c.stage_id LEFT JOIN point p ON p.id = c.point_id"
                " WHERE c.id IN (%s)" % marks, chunk):
            since = migrated.get(card_id, entered)
            day = _day(since)
            out[card_id] = {"id": card_id, "number": (number or "").strip(), "point": point, "point_id": point_id, "items": [], "pieces": 0,
                            "stage": stage, "code": code, "since": since, "days": (today - day).days if day else None, "row_of": None,
                            "_card": {"id": card_id, "webmim_id": webmim_id or "", "webmim_number": number or "", "created_at": created, "items": []}}
        for item_id, order_id, name, qty, buy, brand, season, diameter, code, goods_id in conn.execute(
                "SELECT id, order_id, name, qty, supplier_price, brand_key, season, diameter, code, goods_id FROM order_item"
                " WHERE qty >= 1 AND order_id IN (%s)"
                " ORDER BY id" % marks, chunk):
            if order_id in out:
                out[order_id]["items"].append("%s × %d" % (name, int(qty)))
                out[order_id]["pieces"] += int(qty)
                out[order_id]["_card"]["items"].append({"id": item_id, "name": name, "qty": qty, "supplier_price": buy, "brand_key": brand, "season": season,
                                                        "diameter": diameter, "code": code or "", "goods_id": goods_id or ""})
    return out


def count(conn) -> int:
    """len(queue(conn, …)) without the lines (the counter of «Главная»): the sold orders of `_sold_ids` with a № MIM."""
    records = oth_storage.record_ids(conn)
    return sum(1 for card_id, number in conn.execute(
        "SELECT c.id, c.webmim_number FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (?, ?) AND c.entered_at >= ?"
        " AND c.codes_written_off_at = '' AND c.id NOT IN (SELECT order_id FROM km_skip)", WON + (FROM_DAY,))
        if card_id not in records and (number or "").strip())


def _sold_ids(conn) -> List[int]:
    """The sold orders of the queue's period without the mark, not taken out, not a record of storage (any № MIM)."""
    records = oth_storage.record_ids(conn)
    rows = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (?, ?) AND c.entered_at >= ?"
                        " AND c.codes_written_off_at = '' AND c.id NOT IN (SELECT order_id FROM km_skip) ORDER BY c.id", WON + (FROM_DAY,)).fetchall()
    return [r[0] for r in rows if r[0] not in records]


def queue(conn, today: date, no_number: bool = False, with_bonus: bool = False) -> List[dict]:
    """«К списанию», the oldest first: the sold orders with a № MIM (without it MIM writes nothing off). `no_number`: those without one
    instead (not in the queue, the line of «Обзор»). `with_bonus`: each line gets «Ожидаемый бонус» (bonus), the terms read once."""
    ids = _sold_ids(conn)
    lines = _lines(conn, ids, today)
    out = [lines[i] for i in ids if i in lines and bool(lines[i]["number"]) != no_number]
    rows = km_mark.sheet_rows(conn, [r["id"] for r in out])
    for r in out:
        r["row_of"] = rows.get(r["id"])
    if with_bonus:
        from . import calc_terms
        terms, pricing = calc_terms.list_terms(conn), calc_terms.pricing_of(conn)
        for r in out:
            r["bonus"] = bonus(conn, r["_card"], terms, pricing)
    out.sort(key=lambda r: (r["since"] or "", r["id"]))
    return out


def skipped(conn) -> List[dict]:
    """The orders taken out of the queue; an order deleted since is not shown."""
    return [dict(zip(("id", "reason", "at", "author", "number"), r)) for r in conn.execute(
        "SELECT k.order_id, k.reason, k.at, k.author, c.webmim_number FROM km_skip k JOIN order_card c ON c.id = k.order_id ORDER BY k.at DESC")]


def filtered(rows: List[dict], point_id: Optional[int] = None, code: str = "", old: bool = False, query: str = "") -> List[dict]:
    """The buttons of «К списанию»: a point, «Выполнено» / «Отправлен в ТК», older than OLD_DAYS; the search by № MIM or by the size
    (a part of a position's name, the spaces and «/» not counted)."""
    def flat(text):
        return "".join(ch for ch in str(text).lower() if ch.isalnum())
    q = flat(query)
    out = []
    for r in rows:
        if point_id and r["point_id"] != point_id:
            continue
        if code and r["code"] != code:
            continue
        if old and not (r["days"] is not None and r["days"] > OLD_DAYS):
            continue
        if q and q not in flat(r["number"]) and not any(q in flat(i) for i in r["items"]):
            continue
        out.append(r)
    return out


def _cancel_came(conn, card_id: int, reason: str) -> bool:
    """«Отмена» after the tyres came, the tyres neither in a record of storage nor given to another order, nor a source of a merge."""
    if oth_storage.record_of(conn, card_id) is not None or str(reason or "").startswith((_GIVEN, _TAKEN)):
        return False
    if conn.execute("SELECT 1 FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? AND m.undone_at = ''"
                    " AND s.ref = 0", (card_id,)).fetchone():
        return False
    return order_sheet.tyres_came(conn, card_id)


def total_bonus(rows: List[dict]) -> dict:
    """The total of «Ожидаемый бонус» of the lines; `without`: the orders with «нет бонуса»."""
    known = [r["bonus"]["sum"] for r in rows if r["bonus"]["sum"] is not None]
    return {"sum": round(sum(known), 2), "without": sum(1 for r in rows if r["bonus"]["sum"] is None)}


def unrealized(conn, today: date) -> List[dict]:
    """«Не реализовано»: what MIM must not write off now, by its stage. «Вернули поставщику» (a final stage) only for RETURNED_DAYS after
    the return; «Отмена» after the arrival only of an order with a № MIM."""
    records = oth_storage.record_ids(conn)
    since = (today - timedelta(days=RETURNED_DAYS)).isoformat()
    found: List[tuple] = []
    for card_id, code, reason, number, entered in conn.execute(
            "SELECT c.id, s.code, c.cancel_reason, c.webmim_number, c.entered_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id"
            " WHERE s.code IN (?, ?, ?, ?, 'cancel') ORDER BY c.id", UNREAL[:4]).fetchall():
        kind = code
        if code == RETURNED and str(entered or "")[:10] < since:
            continue
        if code == "cancel":
            if card_id in records or not str(number or "").strip() or oth_storage.refused_number(number) or not _cancel_came(conn, card_id, reason):
                continue
            kind = "cancel_came"
        found.append((card_id, kind))
    lines = _lines(conn, [i for i, _ in found], today)
    out = []
    for card_id, kind in found:
        line = lines[card_id]
        where = line["point"] or "точка не указана"
        line.update(kind=kind, stage=UNREAL_NAMES.get(kind, line["stage"]), next=NEXT[kind],
                    say=("вернули поставщику %d" % line["pieces"]) if kind == RETURNED else "не списывать %d (%s)" % (line["pieces"], where))
        out.append(line)
    return out


def unreal_counts(rows: List[dict]) -> List[tuple]:
    names = {}
    for r in rows:
        names.setdefault(r["kind"], [r["stage"], 0])[1] += 1
    return [(k, names[k][0], names[k][1]) for k in UNREAL if k in names]


def overview(rows: List[dict], unreal: List[dict], no_number: int) -> dict:
    points: Dict[str, list] = {}
    for r in rows:
        p = points.setdefault(r["point"] or "без точки", [0, 0])
        p[0], p[1] = p[0] + 1, p[1] + r["pieces"]
    return {"orders": len(rows), "pieces": sum(r["pieces"] for r in rows), "points": sorted(points.items()),
            "old": sum(1 for r in rows if r["days"] is not None and r["days"] > OLD_DAYS), "no_number": no_number, "bonus": total_bonus(rows),
            "unreal": len(unreal), "unreal_by": unreal_counts(unreal)}


def skip(conn, ids, reason: str, now: str, author: str) -> int:
    """«Убрать из очереди» — only with a reason; the order's journal says it. An order already out: nothing."""
    reason = " ".join(str(reason or "").split())[:REASON_MAX]
    if not reason:
        raise OrderError("Укажите причину: без неё из очереди не убрать.")
    done = 0
    for card_id in sorted({int(i) for i in ids}):
        if not conn.execute("SELECT 1 FROM order_card WHERE id = ?", (card_id,)).fetchone():
            continue
        if conn.execute("INSERT OR IGNORE INTO km_skip (order_id, reason, at, author) VALUES (?,?,?,?)", (card_id, reason, now, author)).rowcount:
            add_event(conn, card_id, now, author, "field", SKIP_EVENT % reason)
            done += 1
    conn.commit()
    if not done:
        raise OrderError("Убирать нечего: заказы уже вне очереди.")
    return done


def unskip(conn, card_id: int, now: str, author: str) -> bool:
    if conn.execute("DELETE FROM km_skip WHERE order_id = ?", (int(card_id),)).rowcount != 1:
        return False
    if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (int(card_id),)).fetchone():
        add_event(conn, int(card_id), now, author, "field", UNSKIP_EVENT)
    conn.commit()
    return True


def bonus_text(b: dict) -> str:
    """«нет бонуса» with its reasons, or what part of the order has none."""
    why = ", ".join(b["why"])
    if b["sum"] is None:
        return "нет бонуса" + (" (%s)" % why if why else "")
    return "без бонуса %d поз. (%s)" % (b["without"], why) if b["without"] else ""


def export(rows: List[dict]) -> bytes:
    """«Excel списка»: the rows of «К списанию» as filtered (queue with_bonus)."""
    import openpyxl
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "К списанию"
    sheet.append(("№ MIM", "Заказ", "Дата", "Точка", "Позиции", "Шт", "Этап", "Ждёт, дн", "Строка таблицы", BONUS_HEAD, "Пометка"))
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for r in rows:
        values = (r["number"], r["id"], (r["since"] or "")[:10], r["point"], "; ".join(r["items"]), r["pieces"], r["stage"], r["days"],
                  "заказ №%d" % r["row_of"] if r["row_of"] else "", r["bonus"]["sum"], bonus_text(r["bonus"]))
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"                    # a text starting with «=», «+», «-», «@» stays text, never a formula
    sheet.append(("Итого", len(rows), "", "", "", sum(r["pieces"] for r in rows), "", "", "", total_bonus(rows)["sum"], ""))
    sheet[sheet.max_row][0].font = Font(bold=True)
    for index, width in enumerate((12, 8, 11, 16, 60, 6, 18, 9, 16, 14, 24), start=1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
