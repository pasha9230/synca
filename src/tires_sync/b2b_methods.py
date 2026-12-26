"""«Как работает клиент» of a B2B client's card (the owner 2026-12-10): three ways of work the administrator switches on for each client,
any together, kept where they always were (b2b_program_client.sells / issues / hands — the same columns, so nothing moves and no data is
lost):

- «Покупает у нас» (`sells`, was «Продаёт»): the client buys at the B2B price — the level of «B2B → Программы» (a discount from the price
  of Avito) when the programs are on — plus its own conditions («Условия»: its % of the brands, its own prices); off, the client still
  orders by its own conditions, as before.
- «Пункт B2B-партнёра» (`issues`, was «Выдаёт»): we bring the orders of our buyers to the client, it gives them out. The client works as one of
  our points: a point of the panel (table `point`) is made for it once and bound to its login (b2b_point), so the orders, «На точке»,
  «Выдал», the returns, the fee of the issue — one fee for a chain, at its end — and «Выплаты точкам» are the points' own (order_report,
  point_payouts), not a second copy. The fee is the point's own rate «point_fee» (₽ for a tyre given out): empty — 0, nothing is counted.
  The other money of our points (the bonus of a tyre sold from ОТХ, a handed-over client, KPI) is 0 for such a point: the client has its
  own programs for that. The point is never offered to the clients nor the site (its name is the client's business).
- «Передаёт клиентов» (`hands`): the button «Передать клиента» of its panel and the bonus of a tyre (b2b_referral, unchanged).

The journal: b2b_program_models (the switches, as before), b2b_point_made, point_rate (the fee, as for any point).

Next (the owner 2026-12-10, NOT made yet): «Партнёрская программа» — the client gives its own link, gets a reward for the orders of the
buyers it brought, the size is a setting. It comes as a fourth method here (a column «refers» of b2b_program_client beside the three, its
reward a setting of «B2B → Программы», the link a token as client_share), counted on the fly as «Передаёт» (b2b_referral) is."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from . import b2b_program as program, users

METHODS = (("sells", "Цена по уровню B2B", "цена по уровню B2B (скидка от цены Авито) и по своим условиям клиента — всё ниже, в «Цены клиента»"),
           ("issues", "Пункт B2B-партнёра", "мы привозим к нему заказы наших покупателей, он выдаёт; вознаграждение — ₽ за выданную шину"),
           ("hands", "Передаёт клиентов", "кнопка «Передать клиента» в его панели; бонус за шину по уровням «B2B → Передачи»"))
FEE_MAX = 100000                              # order_report.MAX_POINT_FEE: the same bound as a point's fee
ZERO_FROM = "2000-01-01"                      # the own rates of a client's point: 0 from before any order (never the general 75 ₽)
ZERO_RATES = ("point_fee", "handoff_fee", "oth_sale_fee", "kpi_bonus")
NAME_MAX = 60                                 # order_points.save_point: the name of a point
_FEE = re.compile(r"^\d{1,6}(?:[.,]\d{1,2})?$")


class MethodError(ValueError):
    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


# ---- the point of a client ----------------------------------------------------------------------------------------------------------

def point_of(conn, login: str) -> Optional[int]:
    """The point bound to the client (made when «Пункт B2B-партнёра» was first switched on); None — never made."""
    row = conn.execute("SELECT b.point_id FROM b2b_point b JOIN point p ON p.id = b.point_id WHERE b.login = ?",
                       (users.normalize(login),)).fetchone()
    return int(row[0]) if row else None


def point_ids(conn) -> frozenset:
    """The points of the B2B clients: never offered to a client of the catalog nor to the site."""
    return frozenset(r[0] for r in conn.execute("SELECT point_id FROM b2b_point"))


def login_of_point(conn, point_id) -> str:
    row = conn.execute("SELECT login FROM b2b_point WHERE point_id = ?", (point_id,)).fetchone() if point_id is not None else None
    return row[0] if row else ""


def issues(conn, login: str) -> bool:
    """«Пункт B2B-партнёра» is on and the client has its point: its panel shows «Выдача»."""
    return program.models(conn, login)["issues"] and point_of(conn, login) is not None


def _free_name(conn, name: str, login: str) -> str:
    name = name[:NAME_MAX]
    if not conn.execute("SELECT 1 FROM point WHERE name = ?", (name,)).fetchone():
        return name
    tail = " · %s" % login
    return name[:NAME_MAX - len(tail)] + tail


def _make_point(conn, login: str, now: str, author: str) -> int:
    """The client's point, once: «B2B: <name>», the panel as its channel (the VK bot writes nothing to it), the address of the client's
    default confirmed address. Its own rates of our points' money are 0 from the start (ZERO_RATES): nothing is counted until the
    administrator types the fee."""
    from . import b2b_clients, order_points
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                  # the point, its rates and its binding: all or nothing, one at a time (two «Сохранить»)
    try:
        found = point_of(conn, login)
        if found is not None:
            conn.rollback()
            return found
        name = users.get_role(conn, login)["display_name"] or login
        addr = next((a["address"] for a in b2b_clients.addresses(conn, login, confirmed_only=True)), "")
        name = _free_name(conn, "B2B: " + name, login)
        order_points.save_point(conn, {"name": name, "channel": order_points.PANEL, "address": addr[:200]}, commit=False)
        point_id = conn.execute("SELECT id FROM point WHERE name = ?", (name,)).fetchone()[0]
        for rate in ZERO_RATES:
            conn.execute("INSERT OR IGNORE INTO point_rate (point_id, name, valid_from, value, created, author) VALUES (?, ?, ?, 0, ?, ?)",
                         (point_id, rate, ZERO_FROM, now, author))
        conn.execute("INSERT INTO b2b_point (login, point_id, created_at, author) VALUES (?, ?, ?, ?)", (login, point_id, now, author))
        b2b_clients._audit(conn, now, author, "b2b_point_made", {"login": login, "point": point_id})       # no commit: inside
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    return point_id


def fee(conn, login: str, day: str) -> Optional[float]:
    """₽ for a tyre the client's point gives out on `day` (its own rate «point_fee»); None — no point or no fee (0)."""
    from . import order_report
    point_id = point_of(conn, login)
    if point_id is None:
        return None
    value = order_report.own_rate(order_report.list_point_rates(conn, point_id), "point_fee", day)
    return value if value else None


def _clean_fee(value) -> float:
    raw = str(value or "").strip().replace(" ", "")
    if not raw:
        return 0.0
    if not _FEE.match(raw) or float(raw.replace(",", ".")) > FEE_MAX:
        raise MethodError("Вознаграждение: число ₽ за шину от 0 до %d (пусто — не начисляется)." % FEE_MAX, "fee")
    return round(float(raw.replace(",", ".")), 2)


# ---- the switches ------------------------------------------------------------------------------------------------------------------

def state(conn, login: str, today: str) -> dict:
    """What the block «Как работает клиент» draws: the three switches, the point and its fee."""
    m = program.models(conn, login)
    point_id = point_of(conn, login)
    name = ""
    if point_id is not None:
        row = conn.execute("SELECT name FROM point WHERE id = ?", (point_id,)).fetchone()
        name = row[0] if row else ""
    return {"sells": m["sells"], "issues": m["issues"], "hands": m["hands"], "point_id": point_id, "point_name": name,
            "fee": fee(conn, login, today), "any": m["sells"] or m["issues"] or m["hands"]}


ORDERS = ("orders", "Заказывает у нас", "корзина и оформление заказа в кабинете; выключено — вместо корзины «Свяжитесь с менеджером» и его "
                                         "телефон. Цены не меняет (цена — «Цена по уровню B2B» выше и условия клиента)")


def may_order(conn, login: str) -> bool:
    """«Заказывает у нас» (the owner 2026-12-26): on for every client unless switched off in its card; off — the cart and the checkout lead
    to «Свяжитесь с менеджером». Nothing of the prices."""
    row = conn.execute("SELECT orders_off FROM b2b_client WHERE login = ?", (users.normalize(login),)).fetchone()
    return not (row and row[0])


def set_orders(conn, login: str, on: bool, now: str, author: str) -> bool:
    """The switch «Заказывает у нас»; journal «b2b_orders_switch». False — already so."""
    from . import b2b_clients
    login = users.normalize(login)
    if may_order(conn, login) == bool(on):
        return False
    conn.execute("INSERT INTO b2b_client (login, orders_off, updated_at, updated_by) VALUES (?, ?, ?, ?) ON CONFLICT (login) DO UPDATE SET "
                 "orders_off = excluded.orders_off, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                 (login, 0 if on else 1, now, author))
    b2b_clients._audit(conn, now, author, "b2b_orders_switch", {"login": login, "on": bool(on)})
    conn.commit()
    return True


def save(conn, login: str, form, today: str, now: str, author: str) -> dict:
    """The switches and the fee of «Пункт B2B-партнёра» from the form (`sells`, `issues`, `hands` = "1"; `fee`). «Пункт B2B-партнёра» on makes the
    client's point once; the fee changes from today (a point's rate: the chains that end from today). Returns {changed, made, fee}."""
    from . import order_report
    login = users.normalize(login)
    value = _clean_fee(form.get("fee")) if "fee" in form else None
    made = False
    if form.get("issues") == "1" and point_of(conn, login) is None:
        _make_point(conn, login, now, author)
        made = True
    fee_changed = False
    point_id = point_of(conn, login)
    if value and point_id is None:      # the fee is the rate of the client's point: without one it was dropped under «Сохранено» (2026-12-25)
        raise MethodError("Вознаграждение платится за выдачу в «Пункте B2B-партнёра»: включите «Пункт B2B-партнёра» и сохраните ещё раз.", "fee")
    if value is not None and point_id is not None:
        fee_changed = bool(order_report.set_point_rates(conn, point_id, today, today, now, author, {"point_fee": value}))
        conn.commit()
    changed = program.set_models(conn, login, {k: form.get(k, "") for k, _n, _h in METHODS}, now, author)
    orders_changed = set_orders(conn, login, form.get(ORDERS[0]) == "1", now, author) if "orders_shown" in form else False   # the card's form only
    return {"changed": changed or made or fee_changed or orders_changed, "made": made, "fee": fee_changed}


# ---- «Цены клиента»: everything about the client's prices in one place -------------------------------------------------------------

def prices(conn, login: str, today: str) -> dict:
    """The client's prices in words: the level of the programs (when they price it), its own conditions, the recommended price."""
    from . import client_prices, client_terms
    s = program.settings(conn)
    m = program.models(conn, login)
    level = program.tier_of(conn, login, today[:7], s) if s["on"] and m["sells"] else None
    rows = client_terms.rows(conn, login)
    own = sorted(rows)
    return {"program_on": bool(s["on"]), "sells": m["sells"], "level": level,
            "own_brands": [k.upper() for k in own[:8]], "own_more": max(0, len(own) - 8), "rec_pct": client_prices.rec_pct(conn),
            "tiers": s["tiers"]}


def waiting_logins(conn) -> List[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT login FROM shop_order ORDER BY login")]


def names(conn) -> Dict[str, str]:
    return {u["login"]: u["display_name"] or u["login"] for u in users.list_users(conn)}
