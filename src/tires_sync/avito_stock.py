"""The number in stock of our ads on Avito, by the supplier's stock (the owner 2026-10-24, «количество в фиде, вариант А»).

The tire category takes no Quantity in the feed, so the number goes through Avito's stock API (stock-management/1): `info` reads it,
`stocks` sets it. Off unless switched on per account (connection kind `avito_stock`: mode off / list / all, the codes of the list, an
optional ceiling, the steps, the exclusions); with the switch off not a single request is made. What goes: a step of the supplier's stock,
never the exact count (`shown`, the owner 2026-12-01; a set of four: whole sets), 0 for an ad that left the feed; an ad whose stock is
unknown (no row in the unload, a row with an error, its own point) or excluded by hand gets nothing.
Only a number that changed is sent; the journal `avito_stock` keeps the last one and how it went, and what Avito showed before our first
send (`--restore` puts that back). A write answered 429 goes again after a pause (RATE_RETRIES), then the rest is «not sent»; a failure
without an answer marks the batch «unknown»; either goes again in the next pass (the number is absolute, so sending it again changes
nothing). The panel's buttons (check, send the chosen ads) run `stock-push` apart from the web request (`start_job`), one at a time per
account (a lock the cycle's pass takes too)."""
from __future__ import annotations

import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import connections, feed_check, store
from .avito import STOCK_INFO_CHUNK, STOCK_MAX, STOCK_SET_CHUNK, AvitoAuthError, AvitoClient, AvitoError, RateLimited

KIND = "avito_stock"
MODES = ("off", "list", "all")
MODE_LABELS = {"off": "выключено", "list": "только позиции из списка", "all": "все объявления"}
MAX_CODES = 500
# (above, shown) in pieces: a stock above `above` shows `shown`, never the exact stock (the owner 2026-12-01: more than 8 and up to 30 → 8,
# more than 30 → 12, more than 48 → 16, more than 62 → 20; up to 8 (in the feed from 4) → 4, as the description's «более 4»)
DEFAULT_STEPS = ((0, 4), (8, 8), (30, 12), (48, 16), (62, 20))
MAX_STEPS = 8
RATE_RETRIES = 2             # a write answered 429 goes again after the pause, at most so many times; then the pass stops (as before)
RATE_PAUSE = 20.0            # seconds after a 429 without a usable Retry-After
RATE_PAUSE_MAX = 60.0
PAUSE = 1.0                  # seconds between two requests: at most 60 a minute, Avito allows 100 for each method
FAILED_PAUSE = timedelta(days=1)   # an ad Avito refused is offered the same number again after a day, not every cycle
MAPPING_CHUNK = 50           # our Ids per request that finds their Avito ids
REFUSAL_STOP = 5             # refusals in a row of one-ad requests: Avito refuses the method itself, the pass stops (not one request per ad)
DOWN_STOP = 2                 # one-ad readings in a row Avito answers 5xx: the service is down, the pass stops (as a failed batch did before)

SKIP_UNKNOWN = "остаток неизвестен (нет в выгрузке или строка с ошибкой)"
SKIP_OWN = "своя точка: остаток не от поставщика"
SKIP_NOT_LISTED = "не в списке"
SKIP_NO_ITEM = "нет номера объявления на Авито"
SKIP_MANY_ITEMS = "у Id несколько живых объявлений на Авито"
SKIP_SAME = "без изменений"
SKIP_NO_CODE = "код позиции по Id не установлен"
SKIP_REFUSED = "Авито отказал, повтор через сутки"
SKIP_EXCLUDED = "исключено вручную"
GONE = "снято из фида"


def moscow_now() -> datetime:
    return datetime.utcnow() + timedelta(hours=3)


def _int(value) -> Optional[int]:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None


def config(conn, account_id: int) -> dict:
    raw = connections.get_config(conn, KIND, account_id)
    mode = raw.get("mode") if raw.get("mode") in MODES else "off"
    cap = _int(raw.get("cap"))
    steps = _steps(raw.get("steps"))
    return {"mode": mode, "codes": [str(c) for c in raw.get("codes") or []],
            "cap": cap if cap is not None and 1 <= cap <= STOCK_MAX else None,
            "steps": steps or [list(step) for step in DEFAULT_STEPS], "exclude": [str(c) for c in raw.get("exclude") or []]}


def _steps(raw) -> List[List[int]]:
    """The saved bands [[above, shown], ...] in order; anything else (an old list of numbers, a broken value): none (the default then)."""
    out = []
    for step in raw if isinstance(raw, list) else []:
        if not (isinstance(step, list) and len(step) == 2):
            return []
        above, show = _int(step[0]), _int(step[1])
        if above is None or show is None or not 0 <= above <= STOCK_MAX or not 1 <= show <= STOCK_MAX:
            return []
        out.append([above, show])
    out.sort()
    return out if len({above for above, _ in out}) == len(out) else []


def shown(stock: int, pack: int, cfg: dict) -> int:
    """What Avito shows for a stock of `stock` pieces: never the supplier's exact count (the owner 2026-12-01: competitors would read
    where we buy; «должен быть выше 4 шт, если прошло в фид»). The largest step not above the stock (steps in pieces, like the
    description's «более 4»); below the first step (an ad kept by hand under the threshold) the first step; none in stock: 0. A set of
    four: whole sets of that."""
    stock, pack = max(0, int(stock or 0)), max(1, int(pack or 1))
    if stock < pack:                             # not one whole set (or none at all): 0
        return 0
    steps = sorted(cfg.get("steps") or DEFAULT_STEPS)
    passed = [show for above, show in steps if stock > above]
    pieces = passed[-1] if passed else steps[0][1]
    return min(max(1, pieces // pack), cfg.get("cap") or STOCK_MAX, STOCK_MAX)


def steps_text(steps) -> str:
    return ", ".join("%d:%d" % (above, show) for above, show in steps)


def parse_steps(text: str) -> List[List[int]]:
    """«больше X шт. → показывать Y» as «X:Y» pairs: «0:4, 8:8, 30:12, 48:16, 62:20»."""
    steps = {}
    for part in re.split(r"[,;\n]+", str(text or "").strip()):
        part = part.strip()
        if not part:
            continue
        found = re.fullmatch(r"(\d{1,6})\s*(?::|=|->|→)\s*(\d{1,6})", part)
        if not found or not 1 <= int(found.group(2)) <= STOCK_MAX or int(found.group(1)) > STOCK_MAX:
            raise ValueError("Ступень «%s»: нужно «остаток больше : показывать», например «30:12»." % part[:20])
        if int(found.group(1)) in steps:
            raise ValueError("Порог %s указан дважды." % found.group(1))
        steps[int(found.group(1))] = int(found.group(2))
    if not steps:
        raise ValueError("Ступени: впишите хотя бы одну (например «0:4, 8:8, 30:12»): точный остаток на Авито не уходит.")
    if len(steps) > MAX_STEPS:
        raise ValueError("Ступеней больше %d." % MAX_STEPS)
    return [[above, steps[above]] for above in sorted(steps)]


def parse_exclude(text: str) -> List[str]:
    """Codes of positions or Ids of ads that never get a number from us."""
    out = []
    for value in re.split(r"[\s,;]+", str(text or "").strip()):
        if not value:
            continue
        if not re.fullmatch(r"[0-9A-Za-z._-]{1,80}", value):
            raise ValueError("Исключение «%s» не похоже на код позиции или Id объявления." % value[:40])
        if value not in out:
            out.append(value)
    if len(out) > MAX_CODES:
        raise ValueError("Исключений больше %d." % MAX_CODES)
    return out


def parse_codes(text: str) -> List[str]:
    codes = []
    for code in re.split(r"[\s,;]+", str(text or "").strip()):
        if not code:
            continue
        if not re.fullmatch(r"[0-9A-Za-z._-]{1,40}", code):
            raise ValueError("Код «%s» не похож на код позиции." % code[:40])
        if code not in codes:
            codes.append(code)
    if len(codes) > MAX_CODES:
        raise ValueError("В списке больше %d кодов." % MAX_CODES)
    return codes


def parse_cap(text: str) -> Optional[int]:
    text = str(text or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{1,6}", text) or not 1 <= int(text) <= STOCK_MAX:
        raise ValueError("Потолок: целое число от 1 до %d или пусто." % STOCK_MAX)
    return int(text)


def save_config(conn, account_id: int, mode: str, codes_text: str, cap_text: str, now: str, author: str,
                exclude_text: Optional[str] = None, steps_text: Optional[str] = None) -> dict:
    """Check and keep the switch of an account; ValueError with a message for the owner when something is wrong. The exclusions and the
    steps left out (None) stay as they were."""
    if mode not in MODES:
        raise ValueError("Неизвестный режим остатков.")
    codes, cap = parse_codes(codes_text), parse_cap(cap_text)
    if mode == "list" and not codes:
        raise ValueError("Режим «только из списка» без кодов: впишите хотя бы один код.")
    before = config(conn, account_id)
    exclude = before["exclude"] if exclude_text is None else parse_exclude(exclude_text)
    steps = before["steps"] if steps_text is None else parse_steps(steps_text)
    cfg = {"mode": mode, "codes": codes, "cap": cap, "steps": steps, "exclude": exclude}
    connections.set_config(conn, KIND, account_id, cfg, now, author)
    store.write_audit(conn, now, author, "avito_stock_config", {"account_id": account_id, "mode": mode, "codes": len(codes), "cap": cap,
                                                                "steps": steps, "exclude": len(exclude)})
    return cfg


@dataclass
class Line:
    ad_id: str
    code: str
    quantity: Optional[int] = None      # what goes to Avito; None: nothing goes
    stock: Optional[int] = None         # the supplier's stock behind it
    pack: int = 1                       # pieces in one unit of the ad: a set of four is 4
    avito_id: Optional[int] = None
    last: Optional[int] = None          # the last number Avito took
    skip: str = ""                      # why nothing goes
    gone: bool = False                  # the ad left the feed: 0
    target: Optional[int] = None        # the number we would show, kept when nothing goes (the preview, the check)


@dataclass
class Plan:
    lines: List[Line]
    note: str = ""                      # why the account gives nothing at all
    stale: bool = False                 # the cycle's record of the codes is not about the published file: the codes are read without it


class _Pacer:
    def __init__(self, sleep: Callable[[float], None]):
        self._sleep, self._first = sleep, True

    def __call__(self) -> None:
        if not self._first:
            self._sleep(PAUSE)
        self._first = False


def _chunks(values: List, size: int) -> Iterable[List]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


def _feed_ids(path: Path) -> Optional[List[str]]:
    try:
        root = ET.parse(str(path)).getroot()
    except (OSError, ET.ParseError):
        return None
    return [ad.findtext("Id") or "" for ad in root.findall("Ad") if ad.findtext("Id")]


def _pack(ad_id: str) -> int:
    found = feed_check.PACK.search(str(ad_id).split("_")[0])
    return int(found.group(1)) if found else 1


def _journal(conn, account_id: int) -> Dict[int, tuple]:
    return {row[0]: row[1:] for row in conn.execute(
        "SELECT avito_id, ad_id, code, quantity, status, at, before_at FROM avito_stock WHERE account_id = ?", (account_id,))}


def _items_of(conn, account_id: int) -> Dict[str, List[int]]:
    out: Dict[str, List[int]] = {}
    for avito_id, ad_id in conn.execute(                    # seen live by the last reading of the cabinet: the status of an ad gone since is never lowered
            "SELECT avito_id, ad_id FROM avito_ad WHERE account_id = ? AND status = 'active' AND ad_id IS NOT NULL AND ad_id != '' "
            "AND seen_at = (SELECT MAX(seen_at) FROM avito_ad WHERE account_id = ?)", (account_id, account_id)):
        out.setdefault(str(ad_id), []).append(int(avito_id))
    return out


def plan(conn, account: dict, parsed, feed_root, cfg: dict, client: Optional[AvitoClient] = None,
         now: Optional[datetime] = None) -> Plan:
    """What each ad of the account's published feed should show (reads only: the base, the feed file, and with `client` Avito's own map of
    our Ids for the ads the daily statistics have not mapped yet)."""
    from . import cycle
    if account.get("feed_mode") == "mirror":
        return Plan([], "перенос чужого файла: коды позиций неизвестны")
    if parsed is None:
        return Plan([], "нет выгрузки поставщика")
    ids = _feed_ids(Path(feed_root) / account["feed_token"] / "avito_feed.xml")
    if not ids:
        return Plan([], "опубликованного фида нет или он пуст")
    codes, recorded = _codes_of(conn, account, Path(feed_root) / account["feed_token"] / "avito_feed.xml", ids, parsed)
    own = {gid for gid, item in store.load_published(conn, account["id"]).items() if item.location == "own"}
    listed = set(cfg["codes"]) if cfg["mode"] == "list" else None
    excluded = set(cfg.get("exclude") or [])
    journal = _journal(conn, account["id"])
    items = _items_of(conn, account["id"])
    lines: List[Line] = []
    offers = getattr(parsed, "offers", {}) or {}

    def names(ad_id, code):
        """What a person may write for the ad: its Id, the position's key in the feed, the supplier's code the catalog shows
        (TS78156, 2392473 — the feed keys positions by another number)."""
        own = str(getattr(offers.get(code), "code", "") or "") if code else ""
        return {n for n in (ad_id, code, own) if n}

    for ad_id in ids:
        code = codes.get(ad_id, "")
        line = Line(ad_id, code, pack=_pack(ad_id))
        lines.append(line)
        if names(ad_id, code) & excluded:
            line.skip = SKIP_EXCLUDED
            continue
        if not code:
            line.skip = SKIP_NO_CODE
            continue
        if listed is not None and not names(ad_id, code) & listed:            # the list takes codes or ad Ids (the field says so)
            line.skip = SKIP_NOT_LISTED
            continue
        offer = parsed.offers.get(code)
        if code in own:
            line.skip = SKIP_OWN
        elif offer is None or code in parsed.issues:
            line.skip = SKIP_UNKNOWN
        else:
            line.stock = max(0, int(offer.stock))
            line.quantity = line.target = shown(line.stock, line.pack, cfg)
    _bind(lines, items, client)
    in_feed = set(ids)
    codes_in_feed = {line.code for line in lines if line.code}
    bound_now = {line.avito_id for line in lines if line.avito_id is not None}
    for avito_id, (ad_id, code, quantity, status, _at, _before) in sorted(journal.items()):
        if ad_id in in_feed or code in codes_in_feed or avito_id in bound_now:     # the position is still in the feed (maybe under another Id)
            continue
        if status == "restored" or (status in ("sent", "failed") and quantity == 0):   # already 0, or Avito refused 0 (a deleted ad): never again
            continue
        if listed is not None and not names(ad_id, code) & listed:
            continue
        if names(ad_id, code) & excluded:
            continue
        lines.append(Line(ad_id, code, quantity=0, avito_id=avito_id, gone=True, target=0))
    now = now or moscow_now()
    for line in lines:
        if line.skip or line.avito_id is None:
            line.quantity = None
        if line.quantity is None:
            continue
        row = journal.get(line.avito_id)
        if row is None:
            continue
        _ad, _code, quantity, status, at, _before = row
        if status == "sent":
            line.last = quantity
            if quantity == line.quantity:
                line.skip, line.quantity = SKIP_SAME, None
        elif status == "failed" and quantity == line.quantity and _recent(at, now):
            line.skip, line.quantity = SKIP_REFUSED, None
    return Plan(lines, stale=not recorded)


def _codes_of(conn, account: dict, path: Path, ids: List[str], parsed) -> Tuple[Dict[str, str], bool]:
    """Id -> the code of its position, the way the cycle's check reads it (cycle.gate): the Ids the cycle recorded for exactly this file,
    the account's bindings (inherited and alias Ids), and only then the Id that is the code itself in this account's own form
    (`<code>[-xN]<suffix>[_rYYYYMMDD]`). An Id none of them explains gets no code: a guess could put one position's number on another."""
    from . import cycle, mirror_feed
    from .settings_store import active_settings
    try:
        saved = json.loads(store.get_state(conn, cycle._inputs_key(account["id"])) or "{}")
    except (ValueError, TypeError):
        saved = {}
    recorded = dict(saved.get("id_codes") or {}) if isinstance(saved, dict) and saved.get("sha") and saved.get("sha") == cycle._sha_of(path) else {}
    bound_ids = mirror_feed.adopted_maps(conn, account["id"])[0]
    eff = connections.effective_settings(conn, account["id"], active_settings(conn))
    bound = cycle._bound_codes(bound_ids, getattr(parsed, "offers", {}) or {}, eff.min_stock, store.load_published(conn, account["id"]))
    by_id: Dict[str, List[str]] = {}
    for code, bound_id in bound_ids.items():
        by_id.setdefault(str(bound_id), []).append(code)
    suffix = connections.feed_style(conn, account["id"])[0]
    out: Dict[str, str] = {}
    for ad_id in ids:
        plain = re.sub(r"-x\d+$", "", ad_id)
        code = recorded.get(ad_id) or bound.get(ad_id) or bound.get(plain)
        if not code:
            mine = by_id.get(ad_id) or by_id.get(plain) or []
            own = mirror_feed.supplier_code(plain)
            code = own if own in mine else mine[0] if len(mine) == 1 else ""        # several bound and none picked over its own: its own (as _bound_codes)
        if not code:
            guess = feed_check._code(ad_id)
            if re.fullmatch(re.escape(guess) + r"(-x\d+)?" + re.escape(suffix) + r"(_r\d{8})?", ad_id) and str(ad_id) not in by_id:
                code = guess
        out[ad_id] = code
    return out, bool(recorded) or bool(saved.get("sha")) and saved.get("sha") == cycle._sha_of(path)


def _recent(at: str, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(at) < FAILED_PAUSE
    except (TypeError, ValueError):
        return False


def _bind(lines: List[Line], items: Dict[str, List[int]], client: Optional[AvitoClient]) -> None:
    """The Avito id of every ad that has something to show: from the base, else (with a client) from Avito's map of our Ids."""
    wanted = [line for line in lines if line.quantity is not None and not line.skip and line.avito_id is None]
    missing = sorted({line.ad_id for line in wanted if line.ad_id not in items})
    found: Dict[str, int] = {}
    if client is not None:
        for chunk in _chunks(missing, MAPPING_CHUNK):
            for ad_id, avito_id in client.avito_ids_for(chunk).items():
                if avito_id:
                    found[str(ad_id)] = int(avito_id)
    for line in wanted:
        known = items.get(line.ad_id) or ([found[line.ad_id]] if line.ad_id in found else [])
        if len(known) > 1:
            line.skip = SKIP_MANY_ITEMS
        elif known:
            line.avito_id = known[0]
        else:
            line.skip = SKIP_NO_ITEM


def _mark(conn, account_id: int, line: Line, quantity: Optional[int], status: str, error: str, now: str) -> None:
    conn.execute(
        "INSERT INTO avito_stock (account_id, avito_id, ad_id, code, quantity, status, error, at) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(account_id, avito_id) DO UPDATE SET ad_id = excluded.ad_id, code = excluded.code, quantity = excluded.quantity, "
        "status = excluded.status, error = excluded.error, at = excluded.at",
        (account_id, line.avito_id, line.ad_id, line.code, quantity, status, error[:300], now))


def _keep_before(conn, account_id: int, line: Line, answer: dict, now: str) -> None:
    unlimited = bool(_field(answer, "is_unlimited", "isUnlimited"))
    quantity = _field(answer, "quantity", "quantity")
    before = int(quantity) if isinstance(quantity, int) and not isinstance(quantity, bool) and not unlimited else None
    conn.execute(
        "INSERT INTO avito_stock (account_id, avito_id, ad_id, code, before_quantity, before_at) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(account_id, avito_id) DO UPDATE SET before_quantity = excluded.before_quantity, before_at = excluded.before_at "
        "WHERE avito_stock.before_at IS NULL",
        (account_id, line.avito_id, line.ad_id, line.code, before, now))


def _client_error(err: AvitoError) -> bool:
    """Avito refused the request itself (a bad id, a bad body): the ads, not the service; the keys (a refused token: any status) and 429
    are not that."""
    return not isinstance(err, AvitoAuthError) and 400 <= err.status < 500 and err.status not in (401, 403, 429)


def _outcome(err: BaseException) -> str:
    """What a failed write left: «not_sent» (429, the keys refused: Avito did not take it), «failed» (Avito refused the request
    itself), «unknown» (5xx, the network, an answer that is not one: it may have gone)."""
    if isinstance(err, (RateLimited, AvitoAuthError)) or (isinstance(err, AvitoError) and err.status in (401, 403)):
        return "not_sent"
    if isinstance(err, AvitoError) and _client_error(err):
        return "failed"
    return "unknown"


def _keys_refused(client: AvitoClient) -> str:
    """The token first, before any request of a pass: refused keys (whatever the status) or a token service down stop the pass at once,
    and are never taken for Avito refusing our ads. Empty when the token is there (it is then kept for the pass)."""
    try:
        client._bearer()
    except (AvitoError, OSError) as err:
        return "токен Авито: %s" % _describe(err)
    return ""


def _server_error(err: AvitoError) -> bool:
    """A 5xx of the reading itself (not 429, not the keys): with `unread`, one ad may be the cause, not the service."""
    return not isinstance(err, (RateLimited, AvitoAuthError)) and err.status >= 500


def read_info(client: AvitoClient, avito_ids: List[int], pace: Callable[[], None],
              unread: Optional[Dict[int, str]] = None) -> Tuple[Dict[int, dict], Dict[int, str]]:
    """Avito's stock of these ads: (answers by id, refusals by id). A refused batch is asked again one ad at a time (one dead id fails a
    whole batch). A failure of the service (429, 5xx, the network, the keys) is raised. With `unread`, a 5xx is asked again one ad at a time
    too: an ad Avito answers 5xx alone goes there (it is not refused: asked again next pass); DOWN_STOP of them in a row: the service, raised."""
    found: Dict[int, dict] = {}
    refused: Dict[int, str] = {}
    in_row, down = [0], [0]

    def refuse(one: int, err: AvitoError) -> None:
        refused[one] = "%s %s" % (err.status, err.message)
        in_row[0] += 1
        if in_row[0] >= REFUSAL_STOP:
            raise AvitoError(err.status, err.code, "Авито отказывает подряд (%d раз): %s" % (in_row[0], err.message))

    def alone(err: AvitoError) -> bool:
        return _client_error(err) or (unread is not None and _server_error(err))

    def miss(one: int, err: AvitoError) -> None:
        if _client_error(err):
            refuse(one, err)
            return
        unread[one] = "%s %s" % (err.status, err.message)
        down[0] += 1
        if down[0] >= DOWN_STOP:
            raise err
    for chunk in _chunks(list(avito_ids), STOCK_INFO_CHUNK):
        pace()
        try:
            for entry in client.stocks_info(chunk):
                if _item_id(entry) is not None:
                    found[_item_id(entry)] = entry
            in_row[0] = down[0] = 0
            continue
        except AvitoError as err:
            if not alone(err):
                raise
            if len(chunk) == 1:
                miss(chunk[0], err)
                continue
        for one in chunk:
            pace()
            try:
                for entry in client.stocks_info([one]):
                    if _item_id(entry) is not None:
                        found[_item_id(entry)] = entry
                in_row[0] = down[0] = 0
            except AvitoError as err:
                if not alone(err):
                    raise
                miss(one, err)
    for one in avito_ids:
        if one not in found and one not in refused and one not in (unread or {}):
            refused[one] = "Авито не вернул остаток"
    return found, refused


def push(conn, client: AvitoClient, account: dict, lines: List[Line], now: datetime, sleep: Callable[[float], None] = time.sleep,
         author: str = "система") -> Dict[str, int]:
    """Send the numbers of `lines` that have one (a write: the client must allow it). Before the first send of an ad, what Avito shows is
    kept for --restore; an ad Avito does not know there is not sent."""
    now_iso = now.isoformat(timespec="seconds")
    counts = {"sent": 0, "failed": 0, "unknown": 0, "not_sent": 0}
    todo = [line for line in lines if line.quantity is not None and not line.skip and line.avito_id is not None]
    if not todo:
        return counts
    refused_keys = _keys_refused(client)
    if refused_keys:
        for line in todo:
            _mark(conn, account["id"], line, line.quantity, "not_sent", refused_keys, now_iso)
        counts["not_sent"] = len(todo)
        conn.commit()
        _audit(conn, account, counts, now_iso, author)
        return counts
    pace = _Pacer(sleep)
    journal = _journal(conn, account["id"])
    fresh = [line for line in todo if journal.get(line.avito_id) is None or not journal[line.avito_id][5]]
    unread: Dict[int, str] = {}
    try:
        found, refused = read_info(client, [line.avito_id for line in fresh], pace, unread) if fresh else ({}, {})
    except (AvitoError, OSError) as err:
        for line in todo:
            _mark(conn, account["id"], line, line.quantity, "not_sent", "чтение остатков: %s" % _describe(err), now_iso)
        counts["not_sent"] = len(todo)
        conn.commit()
        _audit(conn, account, counts, now_iso, author)
        return counts
    ready = []
    for line in todo:
        if line.avito_id in unread:                             # Avito failed on this ad's reading alone: asked again next pass
            _mark(conn, account["id"], line, line.quantity, "not_sent", "чтение остатков: %s" % unread[line.avito_id], now_iso)
            counts["not_sent"] += 1
            continue
        if line.avito_id in refused:
            _mark(conn, account["id"], line, line.quantity, "failed", "чтение остатков: %s" % refused[line.avito_id], now_iso)
            counts["failed"] += 1
            continue
        if line.avito_id in found:
            _keep_before(conn, account["id"], line, found[line.avito_id], now_iso)
        ready.append(line)
    conn.commit()
    stopped = ""
    queue = list(_chunks(ready, STOCK_SET_CHUNK))
    in_row = 0
    while queue:
        chunk = queue.pop(0)
        if stopped:
            for line in chunk:
                _mark(conn, account["id"], line, line.quantity, "not_sent", stopped, now_iso)
            counts["not_sent"] += len(chunk)
            continue
        pace()
        try:
            answers = _set_stocks(client, [(line.avito_id, line.quantity) for line in chunk], sleep)
        except (AvitoError, OSError) as err:
            outcome = _outcome(err)
            if outcome == "failed" and len(chunk) > 1:          # a refused batch changed nothing: one ad at a time finds the one Avito refuses
                queue[0:0] = [[line] for line in chunk]
                continue
            for line in chunk:
                _mark(conn, account["id"], line, line.quantity, outcome, _describe(err), now_iso)
            counts[outcome] += len(chunk)
            in_row = in_row + 1 if outcome == "failed" else 0
            if outcome != "failed":
                stopped = "проход остановлен: %s" % _describe(err)
            elif in_row >= REFUSAL_STOP:
                stopped = "проход остановлен: Авито отказывает подряд (%d раз): %s" % (in_row, _describe(err))
            conn.commit()
            continue
        in_row = 0
        by_id = {_item_id(answer): answer for answer in answers}
        for line in chunk:
            answer = by_id.get(line.avito_id)
            if answer is None:
                _mark(conn, account["id"], line, line.quantity, "unknown", "нет в ответе Авито", now_iso)
                counts["unknown"] += 1
            elif answer.get("success") is True:
                _mark(conn, account["id"], line, line.quantity, "sent", "", now_iso)
                counts["sent"] += 1
            else:
                errors = answer.get("errors") or []
                _mark(conn, account["id"], line, line.quantity, "failed", "; ".join(str(e) for e in errors) or "Авито не принял", now_iso)
                counts["failed"] += 1
        conn.commit()
    _audit(conn, account, counts, now_iso, author)
    return counts


def _set_stocks(client: AvitoClient, pairs: List[Tuple[int, int]], sleep: Callable[[float], None]) -> List[dict]:
    """One write; a 429 (Avito took nothing) goes again after Avito's Retry-After (within RATE_PAUSE_MAX), at most RATE_RETRIES times."""
    from .reliability import retry_after
    for attempt in range(RATE_RETRIES + 1):
        try:
            return client.set_stocks(pairs)
        except RateLimited as err:
            if attempt >= RATE_RETRIES:
                raise
            sleep(retry_after(getattr(err, "retry_after", None), RATE_PAUSE_MAX, RATE_PAUSE))
    raise AssertionError("unreachable")


def _field(entry, snake: str, camel: str):
    """A field of Avito's answer by either spelling (the method's schema writes `item_id`, a part of its text `itemId`)."""
    if not isinstance(entry, dict):
        return None
    return entry[snake] if snake in entry else entry.get(camel)


def _item_id(entry) -> Optional[int]:
    value = _field(entry, "item_id", "itemId")
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _describe(err: BaseException) -> str:
    if isinstance(err, AvitoError):
        return ("%s %s" % (err.status, err.message))[:200]
    return ("%s: %s" % (type(err).__name__, err))[:200]


def _audit(conn, account: dict, counts: Dict[str, int], now_iso: str, author: str, action: str = "avito_stock_push") -> None:
    store.write_audit(conn, now_iso, author, action, dict(counts, account_id=account["id"]))
    conn.commit()


def unrestorable(conn, account_id: int) -> int:
    """Ads whose number we changed and --restore cannot give back: before us Avito showed «no limit», which the API cannot set."""
    return conn.execute("SELECT COUNT(*) FROM avito_stock WHERE account_id = ? AND before_at IS NOT NULL AND before_quantity IS NULL "
                        "AND status != 'restored'", (account_id,)).fetchone()[0]


def summary(conn, account_id: int) -> dict:
    """For the page of the account: how many ads stand at each status, when the last pass was, a few of Avito's refusals."""
    counts = dict(conn.execute("SELECT status, COUNT(*) FROM avito_stock WHERE account_id = ? GROUP BY status", (account_id,)).fetchall())
    last = conn.execute("SELECT MAX(at) FROM avito_stock WHERE account_id = ?", (account_id,)).fetchone()[0]
    refused = [{"code": code, "ad_id": ad_id, "error": error} for code, ad_id, error in conn.execute(
        "SELECT code, ad_id, error FROM avito_stock WHERE account_id = ? AND status = 'failed' ORDER BY at DESC LIMIT 5", (account_id,))]
    return {"counts": counts, "last_at": last or "", "refused": refused}


def restore_lines(conn, account_id: int) -> List[Line]:
    """The ads whose number we changed, with what Avito showed before our first send."""
    return [Line(ad_id, code, quantity=before, avito_id=avito_id, last=quantity) for avito_id, ad_id, code, quantity, before in conn.execute(
        "SELECT avito_id, ad_id, code, quantity, before_quantity FROM avito_stock WHERE account_id = ? AND before_at IS NOT NULL "
        "AND before_quantity IS NOT NULL AND status != 'restored' ORDER BY avito_id", (account_id,))]


def restore(conn, client: AvitoClient, account: dict, now: datetime, sleep: Callable[[float], None] = time.sleep,
            author: str = "система") -> Dict[str, int]:
    """Put back the numbers Avito showed before our first send. Only with the account switched off: else the next cycle sends ours again."""
    if config(conn, account["id"])["mode"] != "off":
        raise ValueError("сначала выключите остатки у аккаунта «%s» (режим «выкл»), потом возвращайте прежние числа" % account["name"])
    now_iso = now.isoformat(timespec="seconds")
    counts = {"restored": 0, "failed": 0, "unknown": 0, "not_sent": 0}
    lines = restore_lines(conn, account["id"])
    stopped = _keys_refused(client) if lines else ""
    pace = _Pacer(sleep)
    queue = list(_chunks(lines, STOCK_SET_CHUNK))
    in_row = 0
    while queue:
        chunk = queue.pop(0)
        if stopped:
            counts["not_sent"] += len(chunk)
            continue
        pace()
        try:
            answers = _set_stocks(client, [(line.avito_id, line.quantity) for line in chunk], sleep)
        except (AvitoError, OSError) as err:
            outcome = _outcome(err)
            if outcome == "failed" and len(chunk) > 1:          # one deleted ad fails the batch: one ad at a time gives the others back
                queue[0:0] = [[line] for line in chunk]
                continue
            if outcome in ("unknown", "failed"):                # unknown: it may have gone; either way the next --restore sends it again
                for line in chunk:
                    _mark(conn, account["id"], line, line.last, outcome, "возврат: %s" % _describe(err), now_iso)
            counts[outcome] += len(chunk)
            in_row = in_row + 1 if outcome == "failed" else 0
            if outcome != "failed" or in_row >= REFUSAL_STOP:
                stopped = _describe(err)
            conn.commit()
            continue
        in_row = 0
        done = {_item_id(a) for a in answers if isinstance(a, dict) and a.get("success") is True}
        for line in chunk:
            if line.avito_id in done:
                _mark(conn, account["id"], line, line.quantity, "restored", "", now_iso)
                counts["restored"] += 1
            else:
                counts["failed"] += 1
        conn.commit()
    _audit(conn, account, counts, now_iso, author, "avito_stock_restore")
    return counts


def info(conn, client: AvitoClient, account: dict, parsed, feed_root, limit: int = 5,
         sleep: Callable[[float], None] = time.sleep) -> Tuple[List[dict], str]:
    """`stock-push --info`: what Avito shows as the stock of a few of our live ads (reads only; the codes of the account's list first).
    Rows: code, ad_id, item_id, ours (the number we would send), answer (Avito's entry as it came) or error."""
    cfg = config(conn, account["id"])
    p = plan(conn, account, parsed, feed_root, dict(cfg, mode="all", codes=[], exclude=[]), client=client)
    if p.note:
        return [], p.note
    listed = set(cfg["codes"])
    bound = [line for line in p.lines if line.avito_id is not None and not line.gone]
    bound.sort(key=lambda line: line.code not in listed)
    chosen = bound[:max(1, limit)]
    if not chosen:
        return [], "ни одно объявление фида не связано с номером на Авито"
    found, refused = read_info(client, [line.avito_id for line in chosen], _Pacer(sleep))
    rows = []
    for line in chosen:
        ours = None if line.stock is None else shown(line.stock, line.pack, cfg)
        rows.append({"code": line.code, "ad_id": line.ad_id, "item_id": line.avito_id, "ours": ours,
                     "answer": found.get(line.avito_id), "error": refused.get(line.avito_id, "")})
    return rows, ""


def _client_for(conn, box, account: dict, http, write: bool) -> Optional[AvitoClient]:
    client_id = connections.get_secret(conn, box, "avito", account["id"], "client_id")
    client_secret = connections.get_secret(conn, box, "avito", account["id"], "client_secret")
    if not client_id or not client_secret:
        return None
    return AvitoClient(client_id, client_secret, http=http, now=time.time, allow_write=write)


def after_cycle(conn, box, feed_root, parsed, results, http, now: Optional[datetime] = None,
                sleep: Callable[[float], None] = time.sleep, out=None, err=None) -> None:
    """After a cycle published its feeds: the numbers of every switched-on account whose feed this cycle published (not one stopped by
    the mass removal guard). An account switched off costs nothing, not a single request; any failure is a warning, never the cycle's."""
    if box is None or parsed is None:
        return
    now = now or moscow_now()
    out, err = out or sys.stdout, err or sys.stderr
    if conn.in_transaction:            # the cycle's own work is done: the rollback below takes back only this step's (push commits in batches,
        conn.commit()                  # so a savepoint would not hold)
    for result in results or []:
        try:
            if not result.ok or result.guard_tripped:
                continue
            account = connections.get_account(conn, result.account_id)
            if account is None or not account["live"]:
                continue
            cfg = config(conn, account["id"])
            if cfg["mode"] == "off":
                continue
            client = _client_for(conn, box, account, http, write=True)
            if client is None:
                continue
            held = lock(feed_root, account["id"], wait=5.0)
            if held is None:
                print("%s: остатки на Авито не отправлены: идёт проверка или отправка с кнопки панели" % account["name"], file=out)
                continue
            try:
                p = plan(conn, account, parsed, feed_root, cfg, client=client, now=now)
                if p.note:
                    print("%s: остатки на Авито не отправлены: %s" % (account["name"], p.note), file=out)
                    continue
                counts = push(conn, client, account, p.lines, now, sleep=sleep)
            finally:
                held.close()
            print("%s: остатки на Авито: %s" % (account["name"], ", ".join("%s %d" % (k, v) for k, v in counts.items())), file=out)
        except Exception as error:      # noqa: BLE001 - the numbers on Avito must never fail a cycle
            conn.rollback()
            print("предупреждение: остатки на Авито не отправлены (%s: %s)" % (type(error).__name__, str(error)[:120]), file=err)


# ---- the panel: preview, check, the buttons' jobs (the owner 2026-12-01) ----

CHECK_KEY = "avito_stock_check:%d"        # app_state: the last «Проверить остатки на Авито» of an account (JSON)
JOB_KEY = "avito_stock_job:%d"            # app_state: the last job a button started (JSON)
SELECTED_KEY = "avito_stock_selected:%d"  # app_state: the Ids chosen for «Передать выбранные» (JSON list), read by the job
LOCK_NAME = ".avito-stock-%d.lock"        # one check or send at a time per account (the cycle's pass takes it too)
SKIP_NOT_CHOSEN = "не выбрано"
JOB_KINDS = ("check", "push", "push_all")


JOB_STALE = timedelta(minutes=30)          # a job «started» longer ago and not ended: its process was stopped


def lock(feed_root, account_id: int, wait: float = 0.0):
    """The account's lock, or None while another check or send of it runs (tried again for up to `wait` seconds: a button's look at it
    holds it for a moment)."""
    from .price_push import _try_lock          # fcntl: imported where it is used
    return _try_lock(feed_root, LOCK_NAME % int(account_id), wait=wait)


def busy(feed_root, account_id: int) -> bool:
    held = lock(feed_root, account_id)
    if held is None:
        return True
    held.close()
    return False


def _json_state(conn, key: str, default):
    try:
        value = json.loads(store.get_state(conn, key) or "null")
    except (TypeError, ValueError):
        return default
    return default if value is None else value


def last_check(conn, account_id: int) -> Optional[dict]:
    data = _json_state(conn, CHECK_KEY % account_id, None)
    return data if isinstance(data, dict) and data.get("at") else None


def job_state(conn, account_id: int, feed_root=None, now: Optional[datetime] = None) -> Optional[dict]:
    """The last job of the account's buttons. «running» from the press until the job writes its end (not by the lock: the process takes it
    a moment after the press, and a look at the lock would hold it from the cycle); a job not ended after JOB_STALE was stopped."""
    data = _json_state(conn, JOB_KEY % account_id, None)
    if not isinstance(data, dict) or not data.get("at"):
        return None
    try:
        age = (now or moscow_now()) - datetime.fromisoformat(data["at"])
    except (TypeError, ValueError):
        age = JOB_STALE
    data["running"] = data.get("state") != "done" and age < JOB_STALE
    return data


def finish_job(conn, account_id: int, text: str, now: Optional[datetime] = None) -> None:
    data = _json_state(conn, JOB_KEY % account_id, {})
    data = data if isinstance(data, dict) else {}
    stamp = (now or moscow_now()).isoformat(timespec="seconds")
    data.setdefault("at", stamp)                 # a job run by hand (`--job` without a button) is shown too
    data.update(state="done", done_at=stamp, result=str(text)[:500])
    store.set_state(conn, JOB_KEY % account_id, json.dumps(data, ensure_ascii=False))
    conn.commit()


def chosen_ids(conn, account_id: int) -> List[str]:
    data = _json_state(conn, SELECTED_KEY % account_id, [])
    return [str(i) for i in data] if isinstance(data, list) else []


def keep_chosen(lines: List[Line], chosen: Iterable[str]) -> None:
    """Only the chosen Ids go: every other line gets nothing (an Id chosen in the preview that left the plan since sends nothing)."""
    wanted = set(chosen)
    for line in lines:
        if line.ad_id not in wanted and line.quantity is not None:
            line.quantity, line.skip = None, line.skip or SKIP_NOT_CHOSEN


def preview(conn, account: dict, parsed, feed_root, now: Optional[datetime] = None) -> dict:
    """«было → станет» without a request to Avito: what the next send would change. With the switch off: as if «все объявления» (shown,
    never sent). An ad whose Avito number is not in the base yet is shown too: the send asks Avito for it."""
    cfg = config(conn, account["id"])
    p = plan(conn, account, parsed, feed_root, cfg if cfg["mode"] != "off" else dict(cfg, mode="all"), client=None, now=now)
    checked = {row.get("ad_id"): row for row in (last_check(conn, account["id"]) or {}).get("rows") or []}
    rows, skipped, same = [], {}, 0
    for line in p.lines:
        if line.skip == SKIP_SAME:
            same += 1
            continue
        if line.target is not None and (line.quantity is not None or line.skip == SKIP_NO_ITEM):
            seen = checked.get(line.ad_id) or {}
            rows.append({"ad_id": line.ad_id, "code": line.code, "last": line.last, "target": line.target, "gone": line.gone,
                         "no_item": line.avito_id is None, "avito": seen.get("avito"), "unlimited": bool(seen.get("unlimited"))})
        elif line.skip:
            skipped[line.skip] = skipped.get(line.skip, 0) + 1
    return {"cfg": cfg, "note": p.note, "stale": p.stale, "rows": rows, "same": same, "skipped": sorted(skipped.items())}


def check(conn, client: AvitoClient, account: dict, parsed, feed_root, now: Optional[datetime] = None,
          sleep: Callable[[float], None] = time.sleep) -> dict:
    """«Проверить остатки на Авито» (reads only): Avito's number for every ad of the feed that has one from us, beside ours; kept for the page."""
    now = now or moscow_now()
    cfg = config(conn, account["id"])
    result = {"at": now.isoformat(timespec="seconds"), "rows": [], "note": "", "error": "", "differ": 0}
    p = plan(conn, account, parsed, feed_root, dict(cfg, mode="all", codes=[], exclude=[]), client=client, now=now)
    chosen = [line for line in p.lines if line.avito_id is not None and line.target is not None]
    result["note"] = p.note or ("" if chosen else "ни одно объявление фида не связано с номером на Авито")
    found: Dict[int, dict] = {}
    refused: Dict[int, str] = {}
    unread: Dict[int, str] = {}
    if chosen:
        try:
            found, refused = read_info(client, [line.avito_id for line in chosen], _Pacer(sleep), unread)
        except (AvitoError, OSError) as err:
            result["error"] = "чтение остатков остановлено: %s" % _describe(err)
    listed = set(cfg["codes"]) if cfg["mode"] == "list" else None
    excluded = set(cfg["exclude"])
    for line in chosen:
        entry = found.get(line.avito_id)
        unlimited = bool(_field(entry, "is_unlimited", "isUnlimited"))
        quantity = _int(_field(entry, "quantity", "quantity"))
        note = (SKIP_EXCLUDED if line.ad_id in excluded or line.code in excluded
                else SKIP_NOT_LISTED if listed is not None and line.code not in listed else GONE if line.gone else "")
        missing = "" if entry is not None or result["error"] else "нет ответа"
        row = {"code": line.code, "ad_id": line.ad_id, "item_id": line.avito_id, "ours": line.target,
               "avito": None if unlimited else quantity, "unlimited": unlimited, "note": note,
               "error": refused.get(line.avito_id) or unread.get(line.avito_id) or missing}
        row["differ"] = entry is not None and (unlimited or quantity != line.target)
        result["rows"].append(row)
    result["differ"] = sum(1 for row in result["rows"] if row["differ"])
    store.set_state(conn, CHECK_KEY % account["id"], json.dumps(result, ensure_ascii=False))
    store.write_audit(conn, result["at"], "система", "avito_stock_check",
                      {"account_id": account["id"], "rows": len(result["rows"]), "differ": result["differ"]})
    conn.commit()
    return result


def start_job(conn, app_cfg: dict, account: dict, kind: str, author: str, now: Optional[datetime] = None,
              ad_ids: Optional[List[str]] = None, popen=None) -> str:
    """A button of the panel: `stock-push` in a process of its own (check: reads only; push: the chosen Ids; push_all: what the cycle would
    send). The text for the owner. Refused while the account's check or send runs, and a send with the switch or the publication off."""
    from .price_push import start
    if kind not in JOB_KINDS:
        raise ValueError(kind)
    now = now or moscow_now()
    feed_root = app_cfg.get("FEED_ROOT")
    name = account["name"]
    if not feed_root:
        return "%s: каталог фидов не задан (TIRES_FEED_ROOT), ничего не запущено." % name
    if kind != "check":
        if config(conn, account["id"])["mode"] == "off":
            return "%s: остатки на Авито выключены — сначала включите их в карточке аккаунта." % name
        if not account["live"]:
            return "%s: публикация аккаунта выключена — остатки не отправляются." % name
        if kind == "push" and not ad_ids:
            return "%s: не выбрано ни одного объявления." % name
    running = job_state(conn, account["id"], now=now)
    if (running and running["running"]) or busy(feed_root, account["id"]):    # a second press before the first job took the lock: refused
        return "%s: уже идёт проверка или отправка остатков — дождитесь конца." % name
    args = [sys.executable, "-m", "tires_sync", "stock-push", "--db", str(app_cfg["DB_PATH"]), "--account", str(account["id"]),
            "--feed-root", str(feed_root), "--unload", str(app_cfg["UNLOAD_PATH"]), "--job"]
    if app_cfg.get("SECRET_KEY_FILE"):
        args += ["--key-file", str(app_cfg["SECRET_KEY_FILE"])]
    if kind == "check":
        args.append("--check-all")
    else:
        args.append("--confirm")
        if kind == "push":
            store.set_state(conn, SELECTED_KEY % account["id"], json.dumps(sorted(set(str(i) for i in ad_ids)), ensure_ascii=False))
            args.append("--selected")
    now_iso = now.isoformat(timespec="seconds")
    store.set_state(conn, JOB_KEY % account["id"], json.dumps(
        {"kind": kind, "at": now_iso, "author": author, "state": "started", "ads": len(ad_ids or [])}, ensure_ascii=False))
    conn.commit()                               # the job reads the choice and writes its end: both are there before it starts
    pid = start(args, popen) if popen is not None else start(args)
    if pid is None:
        finish_job(conn, account["id"], "процесс не запустился", now)
        return "%s: процесс не запустился, ничего не отправлено." % name
    store.write_audit(conn, now_iso, author, "avito_stock_job", {"account_id": account["id"], "kind": kind, "ads": len(ad_ids or [])})
    conn.commit()
    if kind == "check":
        return "%s: проверка запущена — Авито читается пачками по %d, обновите страницу через минуту-другую." % (name, STOCK_INFO_CHUNK)
    return "%s: отправка запущена — итог появится на странице через минуту-другую." % name


MAX_CHOSEN = 5000                         # Ids one «Передать выбранные» takes
JOURNAL_ROWS = 300


def journal_rows(conn, account_id: int, failed: bool = False, limit: int = JOURNAL_ROWS) -> List[dict]:
    """The journal of the page: the last number and how it went for each ad, newest first; `failed`: Avito's refusals and the rest not taken."""
    where = " AND status IN ('failed', 'unknown', 'not_sent')" if failed else ""
    return [{"avito_id": row[0], "ad_id": row[1], "code": row[2], "quantity": row[3], "status": row[4], "error": row[5] or "", "at": row[6] or "",
             "before": row[7]} for row in conn.execute(
        "SELECT avito_id, ad_id, code, quantity, status, error, at, before_quantity FROM avito_stock WHERE account_id = ? AND status != ''"
        + where + " ORDER BY at DESC, avito_id LIMIT ?", (account_id, int(limit)))]
