"""A client's own brands (the owner 2026-12-17): over the channel «Каналы продаж → Панель клиента (B2B)» and the general «Бренды и
наценки» the administrator switches a brand on or off for ONE client, in the tab «Условия» of its card:

- «Как в канале» (no row, the default): the client sees the brand as every client does — the channel's switch, our % of the brand, or
  the client's own % (client_terms);
- «Показывать» ('on'): the client sees the brand even when the channel or the general settings have it off; a brand with no % of ours at
  all goes at the supplier's price (0 %, the same rule as a brand switched on in the channel with no condition) or the client's own %
  when it is set; a brand with ours for some seasons only shows those seasons by our % (never the others at the purchase);
- «Не показывать» ('off'): the client never sees the brand, whatever the channel says.

Only this client changes: the other clients, the channels, the feeds and the prices of Avito are never touched (the flags are read by
client_catalog.client_price and b2b_program.Pricer for this login only). The table: client_brand_flag (bare brand keys, as client_terms).
The journal: client_brand_flag («было → стало» of the brands changed)."""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

from . import store, users

STATES = {"": "Как в канале", "on": "Показывать", "off": "Не показывать"}
MAX_BRANDS = 2000
FIELD = "flag:"                               # the form: «flag:<bare brand>» = "" / on / off


class BrandError(ValueError):
    pass


def _bare(key: str) -> str:
    from .panel.client_catalog import bare_brand
    return bare_brand(key)


def flags(conn, login: str) -> Dict[str, str]:
    """{bare brand: 'on' | 'off'} of the client (no row — «Как в канале»)."""
    if not login:
        return {}
    return {r[0]: r[1] for r in conn.execute("SELECT brand_key, state FROM client_brand_flag WHERE login = ? AND state IN ('on', 'off')",
                                             (users.normalize(login),))}


def on_set(conn, login: str) -> frozenset:
    return frozenset(k for k, v in flags(conn, login).items() if v == "on")


def parse(form) -> Dict[str, str]:
    """{bare brand: state} of a sent form (the fields «flag:<brand>»); a value out of STATES is refused."""
    out: Dict[str, str] = {}
    for name in list(form.keys())[: MAX_BRANDS * 2]:
        if not name.startswith(FIELD):
            continue
        key = _bare(name[len(FIELD):])
        value = str(form.get(name) or "")
        if not key:
            continue
        if value not in STATES:
            raise BrandError("Бренд «%s»: выберите «Как в канале», «Показывать» или «Не показывать»." % key.upper())
        out[key] = value
    return out


def channel_view(conn) -> Tuple[frozenset, frozenset, frozenset]:
    """(the bare brands switched off in the channel «Панель клиента», switched on there with no condition, with a % of ours)."""
    from . import channels, client_terms
    ch = channels.b2b_terms(conn)
    return (frozenset(_bare(k) for k in ch.off), frozenset(_bare(k) for k in ch.plus), frozenset(client_terms.active_ours(conn)))


def in_channel(key: str, view) -> Tuple[bool, str]:
    """(shown by the channel, the word) of a bare brand for every client."""
    off, plus, ours = view
    if key in off:
        return False, "выключен в канале"
    if key in ours:
        return True, "включён, наш %"
    if key in plus:
        return True, "включён без условия — цена поставщика"
    return False, "нет нашего % (выключен в общих настройках)"


OWN_WORD = "показывается по своему % клиента"
SEASONS = {"summer": "лето", "winter": "зима", "all": "всесезонные"}


AVITO_WORD = "показывается по цене Авито (%s); где её нет — %s"


def effect(key: str, view, flag: str, own: Tuple[bool, bool], avito: frozenset = frozenset()) -> Tuple[bool, str]:
    """(the client sees it, the word) — the very rule of client_catalog.client_price, said in words. `own`: the client has its own
    absolute % up to R17, from R18. `avito`: under «Продаёт», the seasons b2b_program.Pricer.avito_seasons gives our Avito price for —
    Pricer.price takes it before the own % of a brand with no % of ours (the owner 2026-12-22: the word says so)."""
    off, plus, ours = view
    if flag == "off":
        return False, "скрыт для клиента"
    seasons = [s for s in SEASONS if s in avito]
    if seasons and any(own) and (flag == "on" or key not in off):
        rest = effect(key, view, flag, own)[1]
        # a diameter with no own %: Avito prices it only when client_price shows it (a season with no % of ours — flag on or the channel's plus)
        where = "" if all(own) or (flag == "on" and key not in ours) or key in plus else " до R17" if own[0] else " от R18"
        return True, AVITO_WORD % (", ".join(SEASONS[s] for s in seasons) + where,
                                   rest[len("показывается "):] if rest.startswith("показывается ") else rest)
    if any(own) and (flag == "on" or key not in off):
        if all(own):
            return True, OWN_WORD
        other = "наш %" if key in ours else "цена поставщика" if flag == "on" or key in plus else "не показывается"
        return True, "%s %s; %s — %s" % ((OWN_WORD, "до R17", "от R18", other) if own[0] else (OWN_WORD, "от R18", "до R17", other))
    if flag == "on":
        if key in ours:
            return True, "показывается, наш % (сезоны без нашего % — нет)"
        return True, "показывается по цене поставщика"
    if key in off:
        return False, "не показывается (выключен в канале)"
    if key in ours or key in plus:
        return True, in_channel(key, view)[1].replace("включён", "показывается", 1)
    return False, "не показывается (нет нашего %)"


def rows(conn, login: str, choices: Iterable[Tuple[str, str]], wanted: Optional[Dict[str, str]] = None, terms: Optional[dict] = None) -> List[dict]:
    """The table «Бренды клиента»: per brand (bare key, label) the channel's word, the client's choice and conditions (or `wanted` and
    `terms` — client_terms rows by the bare key —, the form being checked) and what the client sees."""
    from . import client_terms
    from . import b2b_program
    from .panel.client_catalog import _msk_day
    view = channel_view(conn)
    ours = client_terms.active_ours(conn)                           # client_catalog.own_price: the own % acts where we have no % of the season
    program = b2b_program.pricer(conn, login, _msk_day())          # «Продаёт»: the price of Avito goes first (the same Pricer as the price)
    have = flags(conn, login)
    own = client_terms.rows(conn, login)
    out = []
    for key, label in choices:
        row = own.get(key, client_terms.EMPTY)
        row_new = terms.get(key, row) if terms is not None else row
        flag = have.get(key, "")
        new = wanted.get(key, flag) if wanted is not None else flag
        shown, word = in_channel(key, view)
        avito = program.avito_seasons(key) - {o["season"] for o in ours.get(key, ())} if program is not None else frozenset()
        sees, sees_word = effect(key, view, flag, (row[1], row[3]), avito)
        will, will_word = effect(key, view, new, (row_new[1], row_new[3]), avito)
        out.append({"key": key, "label": label, "channel": shown, "channel_word": word, "flag": flag, "new": new,
                    "sees": sees, "sees_word": sees_word, "will": will, "will_word": will_word, "terms": client_terms.row_words(row), "new_terms": client_terms.row_words(row_new),
                    "changed": new != flag or row_new != row})
    return out


def save(conn, login: str, new: Dict[str, str], now: str, author: str) -> Dict[str, List[str]]:
    """Writes the client's choices of the brands given (others stay); returns {brand: [was, now]} in words (empty: nothing changed)."""
    login = users.normalize(login)
    if not users.exists(conn, login) or users.get_role(conn, login)["role"] != "client":
        raise BrandError("Бренды ставятся только клиенту.")
    have = flags(conn, login)
    changes: Dict[str, List[str]] = {}
    for key, value in sorted(new.items()):
        if value not in STATES:
            raise BrandError("Неизвестный выбор у бренда «%s»." % key.upper())
        if have.get(key, "") == value:
            continue
        changes[key.upper()] = [STATES[have.get(key, "")], STATES[value]]
        if value:
            conn.execute("INSERT INTO client_brand_flag (login, brand_key, state, at, author) VALUES (?, ?, ?, ?, ?) ON CONFLICT (login, brand_key) "
                         "DO UPDATE SET state = excluded.state, at = excluded.at, author = excluded.author", (login, key, value, now, author))
        else:
            conn.execute("DELETE FROM client_brand_flag WHERE login = ? AND brand_key = ?", (login, key))
    if changes:
        store.write_audit(conn, now, author, "client_brand_flag", {"login": login, "changes": changes})      # commits
    return changes
