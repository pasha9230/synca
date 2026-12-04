"""«Вес и объём» of a position (the owner 2026-12-04): the weight (kg) and the volume (m³) of one tyre, entered by hand in the office on the
card of the position («Товар и фид»), shown there for 1 piece and for a quantity typed, and in the order card for every position and in all.
The unload of WebMIM gives neither (its fields read by webmim.parse_unload hold no weight nor volume), so nothing is filled by itself and
nothing is guessed from the size: a position without a value says so («вес не указан»), never 0. Every change is kept in the log (before →
after, who, when). Nothing of the feed, the prices, the money or the stages reads them; the delivery (КИТ, ПЭК) is later."""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Tuple

MAX_KG = 300.0        # one tyre heavier than this is a typo (a truck tyre is ~70-100 kg)
MAX_M3 = 3.0          # one tyre bigger than this is a typo
MIN_KG, MIN_M3 = 0.01, 0.001   # the smallest value printed (2 digits of kg, 3 of m³): less would show as «0»
_NUMBER = re.compile(r"\d+(\.\d+)?")


class SpecError(ValueError):
    pass


def parse(text, what: str, limit: float) -> Optional[float]:
    """A number typed: «9,8», «0.061»; empty = not given (None). Zero, negative, too big or not a number: SpecError."""
    raw = str(text or "").replace(" ", "").replace(" ", "").replace(",", ".").strip()
    if raw == "":
        return None
    if not _NUMBER.fullmatch(raw):
        raise SpecError("%s — введите число, например %s." % (what, "9,8" if limit == MAX_KG else "0,061"))
    value = float(raw)
    least = MIN_KG if limit == MAX_KG else MIN_M3
    if not least <= value <= limit:
        raise SpecError("%s — от %s до %s (за 1 шт.)." % (what, ("%g" % least).replace(".", ","), ("%g" % limit).replace(".", ",")))
    return value


def get(conn, goods_ids: Iterable[str]) -> Dict[str, dict]:
    """{goods_id: {"weight", "volume", "at", "author"}} of the positions with any value entered."""
    ids = sorted({str(g) for g in goods_ids or () if g})
    out: Dict[str, dict] = {}
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        for g, w, v, at, author in conn.execute(
                "SELECT goods_id, weight_kg, volume_m3, at, author FROM tire_spec WHERE goods_id IN (%s)" % ",".join("?" * len(part)), part):
            out[g] = {"weight": w, "volume": v, "at": at, "author": author}
    return out


def _text(weight: Optional[float], volume: Optional[float]) -> str:
    return "%s · %s" % (kg(weight), m3(volume))


def save(conn, goods_id: str, weight: Optional[float], volume: Optional[float], now: str, author: str) -> Tuple[str, str]:
    """Write the weight and the volume of one tyre (None clears it) and log the change; (before, after) as text, equal when nothing changed."""
    goods_id = str(goods_id or "")
    if not goods_id:
        raise SpecError("Неизвестная позиция.")
    row = conn.execute("SELECT weight_kg, volume_m3 FROM tire_spec WHERE goods_id = ?", (goods_id,)).fetchone()
    before = (row[0], row[1]) if row else (None, None)
    if before == (weight, volume):
        return _text(*before), _text(*before)
    if weight is None and volume is None:
        conn.execute("DELETE FROM tire_spec WHERE goods_id = ?", (goods_id,))
    else:
        conn.execute("INSERT INTO tire_spec (goods_id, weight_kg, volume_m3, at, author) VALUES (?,?,?,?,?) ON CONFLICT(goods_id) DO UPDATE SET "
                     "weight_kg = excluded.weight_kg, volume_m3 = excluded.volume_m3, at = excluded.at, author = excluded.author",
                     (goods_id, weight, volume, now, author))
    conn.execute("INSERT INTO tire_spec_log (goods_id, before, after, at, author) VALUES (?,?,?,?,?)",
                 (goods_id, _text(*before), _text(weight, volume), now, author))
    conn.commit()
    return _text(*before), _text(weight, volume)


def log_of(conn, goods_id: str, limit: int = 20) -> List[dict]:
    return [{"before": b, "after": a, "at": at, "author": who} for b, a, at, who in conn.execute(
        "SELECT before, after, at, author FROM tire_spec_log WHERE goods_id = ? ORDER BY id DESC LIMIT ?", (str(goods_id), limit))]


def _number(value: float, digits: int) -> str:
    text = ("%.*f" % (digits, value)).rstrip("0").rstrip(".")
    whole, _, part = text.partition(".")
    whole = re.sub(r"\B(?=(\d{3})+(?!\d))", " ", whole)
    return whole + ("," + part if part else "")


def kg(value: Optional[float]) -> str:
    return "вес не указан" if value is None else _number(value, 2) + " кг"


def m3(value: Optional[float]) -> str:
    return "объём не указан" if value is None else _number(value, 3) + " м³"


def line(spec: Optional[dict], qty: int = 1) -> dict:
    """What a card prints for `qty` tyres: {"text", "weight", "volume", "known"}; an unknown value is said in words, never 0."""
    spec = spec or {}
    qty = max(int(qty or 0), 0)
    w, v = spec.get("weight"), spec.get("volume")
    weight = None if w is None else w * qty
    volume = None if v is None else v * qty
    if w is None and v is None:
        return {"text": "вес не указан", "weight": None, "volume": None, "known": False}
    return {"text": _text(weight, volume), "weight": weight, "volume": volume, "known": True}


def order_rows(conn, items: Iterable[dict]) -> dict:
    """The order card, compact (the owner 2026-12-04): `by_item` {item id: "1 шт: … / N шт: …"} for the positions with a value (the point's
    own tyres, `orders.POINT_GOODS`, are not counted), and one line of the total of the values known; `missing` the positions without them."""
    items = [i for i in items or () if i.get("goods_id") and i.get("goods_id") != "point" and int(i.get("qty") or 0) > 0]
    specs = get(conn, [i["goods_id"] for i in items])
    by_item, weight, volume, no_weight, no_volume = {}, 0.0, 0.0, 0, 0
    for i in items:
        spec = specs.get(i["goods_id"])
        qty = int(i.get("qty") or 0)
        if spec:
            by_item[i.get("id")] = "1 шт: %s / %d шт: %s" % (line(spec, 1)["text"], qty, line(spec, qty)["text"])
        if spec and spec.get("weight") is not None:
            weight += spec["weight"] * qty
        else:
            no_weight += 1
        if spec and spec.get("volume") is not None:
            volume += spec["volume"] * qty
        else:
            no_volume += 1
    if not by_item:                                                 # no data at all: no line (the owner: do not clutter the card)
        total = ""
    else:
        total = _text(weight if no_weight < len(items) else None, volume if no_volume < len(items) else None)
        missing = max(no_weight, no_volume)
        if missing:
            total += " (без данных позиций: %d)" % missing
    return {"by_item": by_item, "total": total, "pieces": sum(int(i.get("qty") or 0) for i in items)}
