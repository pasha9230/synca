"""The stock a client of /shop reads (the owner 2026-12-08): a position is shown from `min_show` pieces (4); its stock is a word, never
the number — «мало» below the first bound, «более 8» … «более 48» between them, «много» above the last; the buyer of a shared link
reads only «остаток мало» below `share_few` (12). Every bound is a setting of «B2B → Настройки» (app_state, JSON), journal
«b2b_stock_rules». The stock itself is the catalog's (the loads of the suppliers, refreshed hourly with the feed)."""
from __future__ import annotations

import json
from typing import Dict, List

from . import store

KEY = "shop.stock_rules"
DEFAULTS = {"min_show": 4, "bounds": [8, 12, 24, 48, 62], "share_few": 12}
MAX_VALUE = 10000
FEW, MANY = "мало", "много"


def rules(conn) -> Dict:
    """The rules in force: the defaults where nothing (or nothing sound) is kept."""
    try:
        kept = json.loads(store.get_state(conn, KEY) or "{}")
    except (TypeError, ValueError):
        kept = {}
    out = dict(DEFAULTS, bounds=list(DEFAULTS["bounds"]))
    if isinstance(kept, dict):
        if isinstance(kept.get("min_show"), int) and 1 <= kept["min_show"] <= MAX_VALUE:
            out["min_show"] = kept["min_show"]
        b = kept.get("bounds")
        if isinstance(b, list) and len(b) >= 2 and all(isinstance(x, int) and 1 <= x <= MAX_VALUE for x in b) and b == sorted(set(b)):
            out["bounds"] = b
        if isinstance(kept.get("share_few"), int) and 1 <= kept["share_few"] <= MAX_VALUE:
            out["share_few"] = kept["share_few"]
    return out


def word(stock, r: Dict) -> str:
    """«мало» / «более N» / «много»: 8–12 «более 8», 13–24 «более 12», 25–48 «более 24», 49–62 «более 48» (the bounds of `r`)."""
    n, bounds = int(stock), r["bounds"]
    if n < bounds[0]:
        return FEW
    if n > bounds[-1]:
        return MANY
    label = bounds[0]
    for b in bounds[1:-1]:
        if n > b:
            label = b
    return "более %d" % label


def share_word(stock, r: Dict) -> str:
    """What the buyer of a shared link reads: «остаток мало» below share_few, nothing else."""
    return "остаток мало" if int(stock) < r["share_few"] else ""


class RulesError(ValueError):
    def __init__(self, message: str, field: str = ""):
        super().__init__(message)
        self.field = field


def _int(value, name: str, field: str) -> int:
    text = str(value or "").strip()
    if not text.isdigit() or not 1 <= int(text) <= MAX_VALUE:
        raise RulesError("%s: целое число от 1 до %d." % (name, MAX_VALUE), field)
    return int(text)


def clean(form) -> Dict:
    """The form of «B2B → Настройки → Остатки»: min_show, b1…b5 rising, share_few. RulesError with the field otherwise."""
    out = {"min_show": _int(form.get("min_show"), "Показывать от", "min_show"),
           "bounds": [_int(form.get("b%d" % i), "Граница %d" % i, "b%d" % i) for i in range(1, 6)],
           "share_few": _int(form.get("share_few"), "«Остаток мало» у покупателя", "share_few")}
    if out["bounds"] != sorted(set(out["bounds"])):
        raise RulesError("Границы — по возрастанию, без повторов (например 8, 12, 24, 48, 62).", "b1")
    return out


def save(conn, form, now: str, author: str) -> bool:
    """True when changed; the journal keeps was → now."""
    new, before = clean(form), rules(conn)
    if new == before:
        return False
    conn.execute("INSERT OR REPLACE INTO app_state VALUES (?, ?)", (KEY, json.dumps(new)))
    store.write_audit(conn, now, author, "b2b_stock_rules", {"was": before, "now": new})
    conn.commit()
    return True


def scale(r: Dict) -> List[str]:
    """The words in order, for the settings page («мало», «более 8», …, «много»)."""
    b = r["bounds"]
    return ["%s: меньше %d" % (FEW, b[0])] + ["более %d: %d–%d" % (b[0], b[0], b[1])] + \
        ["более %d: %d–%d" % (b[i], b[i] + 1, b[i + 1]) for i in range(1, len(b) - 1)] + ["%s: больше %d" % (MANY, b[-1])]
