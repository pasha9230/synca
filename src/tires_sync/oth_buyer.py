"""«Есть покупатель» of «Согласование возврата» checked in MIM (the owner 2026-12-08, answer 11): the tyres of an order on the agreement of
their return are not sold at once. The office presses «Есть покупатель — проверить в MIM»: the panel asks MIM whether the position (its goods
id) lies in the needed quantity on the MIM warehouse of the OTH of the order's point («Территории → СПб-регион → Склады партнёры»).

- Yes: the order goes back to «На ОТХ» (as «не возвращаем» of the task of the return does, order_oth._back_to_oth: no rule of the stage, nothing
  to the client) and is sold the usual way («Продать» of the point, «Новый клиент», «Взять с ОТХ»): payouts and bonuses by their rules. The
  seventh day counts again from the move.
- No, or fewer: refused, the order stays where it is; the journal of the order says what MIM has.
- MIM not read: refused («проверить не удалось»), nothing is sold.

MIM is only read: the stock by «Проценка» (POST /api/v2/assessment/goods-pack: storage_id, goods_id, available_quantity), the list of the
warehouses by GET /api/v2/territories. Nothing is made in MIM. Which warehouse is a point's: «Подключения → WebMIM → Склады ОТХ точек»
(the owner picks it from the list MIM gives, or types its number; «Найти склад по шине» shows which warehouses hold a tyre).
Kept in app_state: STORAGE_KEY {point id: {"id", "name"}}, LIST_KEY {"at", "rows": [{"id", "name", "parent"}], "error"}."""
from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional, Tuple

from . import order_oth, orders

STORAGE_KEY = "webmim_oth_storage"
LIST_KEY = "webmim_oth_storage_list"
TERRITORIES = "/api/v2/territories"
ID_KEYS = ("id", "territoryId", "territory_id", "storageId", "storage_id", "rn", "code")
NAME_KEYS = ("name", "title", "territoryName", "territory_name", "storageName", "storage_name", "fullName", "caption", "description")
PARENT_KEYS = ("parentName", "parent_name", "regionName", "region", "parent", "parentId", "parent_id", "type")
NESTED_KEYS = ("children", "items", "storages", "warehouses", "territories", "data")
MAX_ROWS = 2000
WHERE = "«Подключения → WebMIM → Склады ОТХ точек»"
STAGES = (orders.RETURN_AGREE, orders.RETURN_GIVEN)


class BuyerError(ValueError):
    pass


def _audit(conn, now: str, author: str, action: str, detail: dict) -> None:
    conn.execute("INSERT INTO audit (at, author, action, detail) VALUES (?,?,?,?)", (now, author, action, json.dumps(detail, ensure_ascii=False)))


def _read(conn, key: str, default):
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    try:
        value = json.loads(row[0]) if row and row[0] else default
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def _write(conn, key: str, value) -> None:
    conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (key, json.dumps(value, ensure_ascii=False)))


def _ident(value) -> str:
    """A number of MIM as text: 123, «123», 123.0 → «123»; anything else ''."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value if value is not None else "").strip()
    return text if text.isascii() and text.isdigit() and len(text) <= 20 else ""


def clean_id(value) -> str:
    """A number of a warehouse typed by a person: digits only, up to 20; '' clears it. BuyerError: anything else."""
    text = str(value or "").strip()
    if not text:
        return ""
    found = _ident(text)
    if not found:
        raise BuyerError("Номер склада MIM — только цифры (например, 123456).")
    return found


# ---- the list of the warehouses of MIM ---------------------------------------------------------------------------------------------------

def _first(row: dict, keys) -> object:
    for key in keys:
        if key in row and row[key] not in (None, "", [], {}):
            return row[key]
    return None


def parse_storages(data, parent: str = "", depth: int = 0) -> List[dict]:
    """The answer of /api/v2/territories, whatever its shape (a list, {"items": [...]}, nested children): [{"id", "name", "parent"}], each id
    once. A row without a number is left out."""
    out: List[dict] = []
    if depth > 4:
        return out
    if isinstance(data, dict):
        nested = next((data[k] for k in NESTED_KEYS if isinstance(data.get(k), list)), None)
        if nested is not None and _ident(_first(data, ID_KEYS)) == "":
            return parse_storages(nested, parent, depth + 1)
        data = [data]
    if not isinstance(data, list):
        return out
    for row in data:
        if not isinstance(row, dict):
            continue
        number = _ident(_first(row, ID_KEYS))
        name = " ".join(str(_first(row, NAME_KEYS) or "").split())[:200]
        upper = _first(row, PARENT_KEYS)
        upper = " ".join(str(upper.get("name", "") if isinstance(upper, dict) else (upper or "")).split())[:200] or parent
        if number:
            out.append({"id": number, "name": name or "склад %s" % number, "parent": upper})
        for key in NESTED_KEYS:
            if isinstance(row.get(key), list):
                out.extend(parse_storages(row[key], name or parent, depth + 1))
    seen, unique = set(), []
    for row in out:
        if row["id"] not in seen:
            seen.add(row["id"])
            unique.append(row)
    return unique[:MAX_ROWS]


def storage_list(conn) -> dict:
    """The list last read from MIM: {"at", "rows", "error"}; nothing read yet: rows empty."""
    found = _read(conn, LIST_KEY, {})
    return {"at": str(found.get("at") or ""), "rows": [r for r in found.get("rows") or [] if isinstance(r, dict) and r.get("id")],
            "error": str(found.get("error") or "")}


def refresh_list(conn, client, now: str, author: str) -> Tuple[bool, str]:
    """«Обновить список»: GET /api/v2/territories (a read). (done, the answer for the person). A failed read keeps the list read before."""
    try:
        rows = parse_storages(client.get(TERRITORIES))
    except Exception as err:                                                  # noqa: BLE001 - told to the person, the old list stays
        logging.getLogger("tires_sync.orders").warning("the warehouses of MIM were not read (%s)", type(err).__name__)
        _write(conn, LIST_KEY, dict(storage_list(conn), error="%s: список не прочитан (%s)" % (now[:16].replace("T", " "), _why(err))))
        conn.commit()
        return False, "Список складов MIM не прочитан (%s). Номер склада можно ввести вручную." % _why(err)
    _write(conn, LIST_KEY, {"at": now, "rows": rows, "error": "" if rows else "MIM вернул пустой список"})
    _audit(conn, now, author, "oth_mim_storage_list", {"count": len(rows)})
    conn.commit()
    if not rows:
        return False, "MIM вернул пустой список складов. Номер склада можно ввести вручную или найти по шине."
    return True, "Список складов MIM обновлён: %d." % len(rows)


def _why(err) -> str:
    from . import webmim_orders
    if isinstance(err, webmim_orders.OrdersError):
        return str(err) or "ошибка MIM"
    if isinstance(err, OSError):
        return "MIM недоступен"
    return "ошибка %s" % type(err).__name__


# ---- the warehouse of each point -----------------------------------------------------------------------------------------------------

def storages(conn) -> Dict[int, dict]:
    """point id → {"id", "name"} of its MIM warehouse of OTH."""
    out: Dict[int, dict] = {}
    for key, value in _read(conn, STORAGE_KEY, {}).items():
        if str(key).isdigit() and isinstance(value, dict) and _ident(value.get("id")):
            out[int(key)] = {"id": _ident(value.get("id")), "name": str(value.get("name") or "")}
    return out


def storage_of(conn, point_id) -> Optional[dict]:
    return storages(conn).get(int(point_id)) if point_id else None


def _name_of(conn, number: str) -> str:
    return next((r["name"] for r in storage_list(conn)["rows"] if r["id"] == number), "")


def set_storage(conn, point_id, value, now: str, author: str) -> bool:
    """The warehouse of a point (the owner): a number from the list or typed; '' clears it. False: nothing changed. The journal: «было → стало»."""
    row = conn.execute("SELECT id, name FROM point WHERE id = ?", (int(point_id),)).fetchone()
    if row is None:
        raise BuyerError("Точка не найдена: обновите страницу.")
    number = clean_id(value)
    kept = _read(conn, STORAGE_KEY, {})
    was = storages(conn).get(int(point_id))
    if (was or {}).get("id", "") == number:
        return False
    if number:
        kept[str(int(point_id))] = {"id": number, "name": _name_of(conn, number)}
    else:
        kept.pop(str(int(point_id)), None)
    _write(conn, STORAGE_KEY, kept)
    _audit(conn, now, author, "oth_mim_storage", {"point": int(point_id), "point_name": row[1], "was": (was or {}).get("id", ""), "now": number,
                                                  "name": _name_of(conn, number) if number else ""})
    conn.commit()
    return True


def label(entry: Optional[dict]) -> str:
    if not entry:
        return "не выбран"
    return "№%s%s" % (entry["id"], " «%s»" % entry["name"] if entry.get("name") else "")


# ---- the stock of MIM ----------------------------------------------------------------------------------------------------------------

def _pieces(value) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return int(value)


def find_by_tyre(conn, client, code: str, brand: str) -> List[dict]:
    """«Найти склад по шине»: the warehouses of MIM holding this article of this brand now, by «Проценка» (a read):
    [{"id", "name", "qty", "goods"}], the most first. OrdersError / OSError: not read (the caller says so)."""
    code, brand = " ".join(str(code or "").split())[:60], " ".join(str(brand or "").split())[:60]
    if not code or not brand:
        raise BuyerError("Укажите артикул и бренд шины, как в выгрузке поставщика.")
    known = {r["id"]: r["name"] for r in storage_list(conn)["rows"]}
    found: Dict[str, dict] = {}
    for row in client.assessment([(code, brand)]):
        where, qty = _ident(row.get("storage_id")), _pieces(row.get("available_quantity"))
        if not where or qty is None:
            continue
        name = " ".join(str(row.get("storage_name") or row.get("storageName") or known.get(where) or "").split())[:200]
        entry = found.setdefault(where, {"id": where, "name": name, "qty": 0, "goods": set()})
        entry["qty"] += qty
        if _ident(row.get("goods_id")):
            entry["goods"].add(_ident(row.get("goods_id")))
    return sorted(({**e, "goods": ", ".join(sorted(e["goods"]))} for e in found.values()), key=lambda e: (-e["qty"], e["id"]))


def needed(conn, card: dict) -> Dict[str, dict]:
    """goods id → {"qty" (the pieces of the order lying at the point), "name"}: what the buyer would take. A position lying there without a
    code of the supplier (out of the feed, typed by hand) cannot be asked of MIM: BuyerError (the whole order is checked or none of it)."""
    here = order_oth.pieces_here(conn, card)
    out: Dict[str, dict] = {}
    for item in card["items"]:
        pieces = int(here.get(item["id"], 0) or 0)
        goods = str(item.get("goods_id") or "")
        if pieces < 1 or goods == orders.POINT_GOODS:
            continue
        if not goods:
            raise BuyerError("у позиции «%s» нет кода поставщика — в MIM её проверить не по чему" % item["name"])
        entry = out.setdefault(goods, {"qty": 0, "name": item["name"], "code": str(item.get("code") or "")})
        entry["qty"] += pieces
    return out


def mim_stock(conn, client, goods: Dict[str, dict], storage: str) -> Dict[str, int]:
    """goods id → the pieces MIM has on `storage` (only the goods asked). Raises when MIM is not read, BuyerError when a position has no
    article or brand to ask by."""
    from .webmim_create import last_unload
    known = last_unload(conn, list(goods))
    pairs = set()
    for gid, entry in goods.items():
        seen = known.get(gid) or {}
        code, brand = seen.get("code") or "", seen.get("brand") or ""
        if not code or not brand:
            raise BuyerError("у позиции «%s» нет артикула или бренда в выгрузке поставщика — спросить MIM не по чему" % entry["name"])
        pairs.add((code, brand))
    have = {gid: 0 for gid in goods}
    for row in client.assessment(sorted(pairs)):
        gid, where, qty = _ident(row.get("goods_id")), _ident(row.get("storage_id")), _pieces(row.get("available_quantity"))
        if gid in have and where == storage and qty is not None:
            have[gid] += qty
    return have


def open_client(conn, box, http):
    """The orders API client of MIM (the battle server: the partners' warehouses are real only there); None when it is not set up."""
    if box is None:
        return None
    from . import webmim_match
    return webmim_match.client_for(conn, box, http, "prod")


def why_not(conn, card: dict) -> Optional[str]:
    """Why the button is not for `card` now; None: it is."""
    if card["stage"].get("code") not in STAGES:
        return "Заказ не на «%s»: проверять нечего." % orders.stage_name(conn, orders.RETURN_AGREE)
    if order_oth.return_plan(conn, card["id"]) is not None:
        return "Возврат уже согласован с поставщиком: сначала «Отменить согласование»."
    if not card.get("point_id"):
        return "У заказа не указана точка: неизвестно, на каком складе ОТХ искать."
    return None


def check(conn, card_id, client, now: str, author: str) -> Tuple[bool, str]:
    """«Есть покупатель — проверить в MIM» (the office). (done, the answer). Done: MIM has every position in the needed quantity on the
    warehouse of the point and the order is on «На ОТХ» again. Every press goes to the order's journal and the audit."""
    card = orders.get_card(conn, card_id)
    label_ = card.get("webmim_number") or str(card["id"])
    blocked = why_not(conn, card)
    if blocked:
        return False, blocked
    point = (card.get("point") or {}).get("name") or "№%s" % card["point_id"]
    storage = storage_of(conn, card["point_id"])
    if storage is None:
        return _refused(conn, card, now, author, "no_storage",
                        "Для точки «%s» не выбран склад ОТХ в MIM — проверить нельзя. Выберите его: %s." % (point, WHERE))
    try:
        goods = needed(conn, card)
    except BuyerError as err:
        return _refused(conn, card, now, author, "no_api", "Проверить в MIM не удалось: %s. Продажа не открыта, уточните у поставщика." % err)
    if not goods:
        return _refused(conn, card, now, author, "nothing", "На точке «%s» по заказу №%s нет шин для продажи (отданы поставщику?)." % (point, label_))
    if client is None:
        return _refused(conn, card, now, author, "no_api", "Проверить в MIM не удалось: не настроен доступ к API MIM на боевом сервере "
                                                         "(«Подключения → WebMIM → Заказы в WebMIM»). Продажа не открыта.")
    try:
        have = mim_stock(conn, client, goods, storage["id"])
    except BuyerError as err:
        return _refused(conn, card, now, author, "no_api", "Проверить в MIM не удалось: %s. Продажа не открыта, уточните у поставщика." % err)
    except Exception as err:                                                  # noqa: BLE001 - MIM not read: nothing is sold
        return _refused(conn, card, now, author, "no_api", "Проверить в MIM не удалось (%s). Продажа не открыта: попробуйте позже или "
                                                         "уточните у поставщика." % _why(err))
    where = "на складе ОТХ точки «%s» (склад MIM %s)" % (point, label(storage))
    short = []
    for gid, entry in goods.items():
        if have.get(gid, 0) <= 0:
            short.append("позиции «%s» нет" % entry["name"])
        elif have[gid] < entry["qty"]:
            short.append("позиции «%s» только %d шт (нужно %d)" % (entry["name"], have[gid], entry["qty"]))
    if short:
        return _refused(conn, card, now, author, "short", "В MIM %s %s — продать нельзя, уточните у поставщика." % (where, "; ".join(short)),
                        have=have)
    found = "; ".join("«%s» %d шт" % (e["name"], have[g]) for g, e in goods.items())
    return _release(conn, card, now, author, "Подтверждено: позиция на складе ОТХ точки «%s» в MIM — %s." % (point, found), have, storage)


def _refused(conn, card: dict, now: str, author: str, why: str, text: str, have: Optional[dict] = None) -> Tuple[bool, str]:
    orders.add_event(conn, card["id"], now, author, "field", "Есть покупатель — проверка в MIM: %s" % text, level="yellow")
    _audit(conn, now, author, "oth_mim_check", {"order": int(card["id"]), "ok": False, "why": why, "have": have or {}})
    conn.commit()
    return False, text


def _release(conn, card: dict, now: str, author: str, text: str, have: dict, storage: dict) -> Tuple[bool, str]:
    """MIM confirmed: back to «На ОТХ», on sale (as order_oth._back_to_oth). Tyres given back to the supplier, or the move refused: refused."""
    oth = orders.role_stage(conn, "oth", card)
    held = sum(order_oth.pieces_here(conn, card).values())
    ordered = sum(int(i["qty"]) for i in card["items"] if int(i["qty"]) >= 1)
    why = "часть шин уже отдана поставщику" if held < ordered else ("в воронке нет этапа «На ОТХ»" if oth is None else "")
    if not why:
        try:                                    # entering «На ОТХ» drops the marks «На возврат» of the stay (order_oth.detach): the tyres stay whole
            moved = orders.move_card(conn, card["id"], oth["id"], now, author, fire_rules=False)
        except orders.OrderError as err:
            moved, why = False, str(err) or "перенос не разрешён"
        if moved:
            orders.add_event(conn, card["id"], now, author, "field", "Есть покупатель — %s Заказ снова на «%s»: продайте обычным путём." % (text, oth["name"]))
            _audit(conn, now, author, "oth_mim_check", {"order": int(card["id"]), "ok": True, "storage": storage["id"], "have": have})
            conn.commit()
            return True, "%s Заказ снова на «%s»: продайте обычным путём («Продать» у точки или «Новый клиент»)." % (text, oth["name"])
        if not why:
            conn.rollback()
            return False, "Заказ уже перевели на другой этап: обновите страницу."
    return _refused(conn, card, now, author, "move", "%s Но заказ не возвращён на «На ОТХ»: %s." % (text, why), have=have)
