"""«Заказы → Списание КМ» (the owner 2026-12-07, stage 1 of plans km): what waits for the write-off of the marking codes and what is not sold.

«К списанию» is counted, never stored: every order on a stage of the role «Выполнено» / «Отправлен в ТК» with an empty «Списание»
(codes_written_off_at), not a record of storage of «На ОТХ» (km_mark.markable), not taken out by hand (km_skip, with a reason in the order's
journal). An order sold from «На ОТХ» is there as any sold order; when its row of the Google sheet is the client's order's (a sale by the
point, km_mark.sheet_rows) the mark goes to both.
«Не реализовано» — the tyres MIM must not write off: on «На ОТХ», «Согласование возврата», «Вернули поставщику», and «Отмена» after the
tyres came (order_sheet.tyres_came) of an order that is no record, was not split to a record, nor gave its tyres to another order.
«Бонус (условие бренда) ₽» (the owner 2026-12-07): only the supplier's % of a bonus brand in «Условия расчёта» on the day of the order
(bonus), ЁЖ never; «нет бонуса» otherwise, never a made-up 0."""
from __future__ import annotations

import io
from datetime import date, datetime
from typing import Dict, List, Optional

from . import km_mark, order_sheet, orders, oth_storage
from .orders import OrderError, add_event

OLD_DAYS = 14
WON = km_mark.WON
UNREAL = ("oth", orders.RETURN_AGREE, orders.RETURN_GIVEN, "cancel_came")
UNREAL_NAMES = {"cancel_came": "Отмена после приезда"}
NEXT = {"oth": "продадут → сам уйдёт в «К списанию»", orders.RETURN_AGREE: "вернут → «вернули поставщику»",
        orders.RETURN_GIVEN: "закрывается после ответа MIM", "cancel_came": "шины приезжали: проверьте, где они (ОТХ или возврат)"}
SKIP_EVENT = "Убран из очереди «Списание КМ»: %s"
UNSKIP_EVENT = "Возвращён в очередь «Списание КМ»"
REASON_MAX = 200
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
        term = calc_terms.pick(terms, item.get("brand_key") or "", item.get("season") or "", item.get("diameter"), day, pricing) if buy > 0 else None
        reason = ("нет закупки" if buy <= 0 else "нет условия" if term is None else
                  "скидка в цене MIM" if term["kind"] != calc_terms.BONUS else "«Поставщик %» пуст" if not term["supplier_counted"] else "")
        if reason:
            why[reason] = why.get(reason, 0) + 1
            continue
        total, known = total + round(round(buy * qty, 2) * term["supplier_counted"] / 100.0, 2), True
    return {"sum": round(total, 2) if known else None, "without": sum(why.values()), "why": why}


def _line(conn, card: dict, today: date) -> dict:
    since = orders.stage_since(conn, card)
    day = _day(since)
    items = [i for i in card["items"] if int(i["qty"]) >= 1]
    return {"id": card["id"], "number": (card["webmim_number"] or "").strip(), "point": card["point"]["name"] if card["point"] else "",
            "point_id": card["point_id"], "items": ["%s × %d" % (i["name"], int(i["qty"])) for i in items],
            "pieces": sum(int(i["qty"]) for i in items), "stage": card["stage"]["name"], "code": card["stage"]["code"],
            "since": since, "days": (today - day).days if day else None}


def queue(conn, today: date, with_bonus: bool = True) -> List[dict]:
    """«К списанию», the oldest first."""
    records = oth_storage.record_ids(conn)
    rows = conn.execute("SELECT c.id FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code IN (?, ?)"
                        " AND c.codes_written_off_at = '' AND c.id NOT IN (SELECT order_id FROM km_skip) ORDER BY c.id", WON).fetchall()
    ids = [r[0] for r in rows if r[0] not in records]
    sheet_rows = km_mark.sheet_rows(conn, ids)
    from . import calc_terms
    terms, pricing = (calc_terms.list_terms(conn), calc_terms.pricing_of(conn)) if with_bonus else (None, None)
    out = []
    for card_id in ids:
        card = orders.get_card(conn, card_id)
        line = dict(_line(conn, card, today), row_of=sheet_rows.get(card_id))
        if with_bonus:
            line["bonus"] = bonus(conn, card, terms, pricing)
        out.append(line)
    out.sort(key=lambda r: (r["since"] or "", r["id"]))
    return out


def skipped(conn) -> List[dict]:
    return [dict(zip(("id", "reason", "at", "author", "number"), r)) for r in conn.execute(
        "SELECT k.order_id, k.reason, k.at, k.author, COALESCE(c.webmim_number, '') FROM km_skip k LEFT JOIN order_card c ON c.id = k.order_id"
        " ORDER BY k.at DESC")]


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


def total_bonus(rows: List[dict]) -> dict:
    known = [r["bonus"]["sum"] for r in rows if r["bonus"]["sum"] is not None]
    return {"sum": round(sum(known), 2), "without": sum(1 for r in rows if r["bonus"]["sum"] is None)}


def _cancel_came(conn, card_id: int, reason: str) -> bool:
    """«Отмена» after the tyres came, the tyres neither in a record of storage nor given to another order, nor a source of a merge."""
    if oth_storage.record_of(conn, card_id) is not None or str(reason or "").startswith((_GIVEN, _TAKEN)):
        return False
    if conn.execute("SELECT 1 FROM order_merge_source s JOIN order_merge m ON m.id = s.merge_id WHERE s.order_id = ? AND m.undone_at = ''"
                    " AND s.ref = 0", (card_id,)).fetchone():
        return False
    return order_sheet.tyres_came(conn, card_id)


def unrealized(conn, today: date) -> List[dict]:
    """«Не реализовано»: what MIM must not write off now, by its stage; «Отмена» after the arrival only of an order with a № MIM."""
    records = oth_storage.record_ids(conn)
    out = []
    for card_id, code, reason, number in conn.execute(
            "SELECT c.id, s.code, c.cancel_reason, c.webmim_number FROM order_card c JOIN order_stage s ON s.id = c.stage_id"
            " WHERE s.code IN (?, ?, ?, 'cancel') ORDER BY c.id", UNREAL[:3]).fetchall():
        kind = code
        if code == "cancel":
            if card_id in records or not str(number or "").strip() or oth_storage.refused_number(number) or not _cancel_came(conn, card_id, reason):
                continue
            kind = "cancel_came"
        card = orders.get_card(conn, card_id)
        line = _line(conn, card, today)
        where = line["point"] or "точка не указана"
        line.update(kind=kind, stage=UNREAL_NAMES.get(kind, line["stage"]), next=NEXT[kind],
                    say=("вернули поставщику %d" % line["pieces"]) if kind == orders.RETURN_GIVEN else "не списывать %d (%s)" % (line["pieces"], where))
        out.append(line)
    return out


def unreal_counts(rows: List[dict]) -> List[tuple]:
    names = {}
    for r in rows:
        names.setdefault(r["kind"], [r["stage"], 0])[1] += 1
    return [(k, names[k][0], names[k][1]) for k in UNREAL if k in names]


def overview(rows: List[dict], unreal: List[dict]) -> dict:
    points: Dict[str, list] = {}
    for r in rows:
        p = points.setdefault(r["point"] or "без точки", [0, 0])
        p[0], p[1] = p[0] + 1, p[1] + r["pieces"]
    return {"orders": len(rows), "pieces": sum(r["pieces"] for r in rows), "points": sorted(points.items()),
            "old": sum(1 for r in rows if r["days"] is not None and r["days"] > OLD_DAYS), "bonus": total_bonus(rows),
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
    """«Excel списка»: the rows of «К списанию» as filtered."""
    import openpyxl
    from openpyxl.styles import Font
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "К списанию"
    head = ("№ MIM", "Заказ", "Дата", "Точка", "Позиции", "Шт", "Этап", "Ждёт, дн", "Бонус (условие бренда) ₽", "Пометка")
    sheet.append(head)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for r in rows:
        b = r["bonus"]
        sheet.append((r["number"], r["id"], (r["since"] or "")[:10], r["point"], "; ".join(r["items"]), r["pieces"], r["stage"], r["days"],
                      b["sum"], bonus_text(b)))
    total = total_bonus(rows)
    sheet.append(("Итого", len(rows), "", "", "", sum(r["pieces"] for r in rows), "", "", total["sum"], ""))
    sheet[sheet.max_row][0].font = Font(bold=True)
    for index, width in enumerate((12, 8, 11, 16, 60, 6, 18, 9, 14, 24), start=1):
        sheet.column_dimensions[openpyxl.utils.get_column_letter(index)].width = width
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
