from __future__ import annotations

import dataclasses
import json
import math
import re
import secrets
import sqlite3
from datetime import datetime
from typing import Dict, List, Optional

from . import store
from .secretbox import SecretBox, SecretKeyError, mask

CHECK_INTERVAL_SECONDS = 10
STATUS_LIMIT = 200


def supplier_owner(supplier_id: int) -> int:
    """Connection owner id of a supplier: the first supplier keeps the original row (owner 0)."""
    return 0 if supplier_id == 1 else supplier_id


def _ensure_first_supplier(conn) -> None:
    if conn.execute("SELECT 1 FROM supplier WHERE id = 1").fetchone() is None:
        conn.execute("INSERT INTO supplier (id, name, created) VALUES (1, 'WebMIM', ?)", ("",))
        conn.commit()


def list_suppliers(conn) -> List[dict]:
    _ensure_first_supplier(conn)
    off = suppliers_off(conn)
    return [{"id": r[0], "name": r[1], "created": r[2], "on": r[0] not in off}
            for r in conn.execute("SELECT id, name, created FROM supplier ORDER BY id")]


def get_supplier(conn, supplier_id: int) -> Optional[dict]:
    _ensure_first_supplier(conn)
    row = conn.execute("SELECT id, name, created FROM supplier WHERE id = ?", (supplier_id,)).fetchone()
    return {"id": row[0], "name": row[1], "created": row[2], "on": row[0] not in suppliers_off(conn)} if row else None


def suppliers_off(conn) -> frozenset:
    """The ids of the suppliers switched off (the owner 2026-12-09): their positions are used nowhere — no feed, catalog, search, site,
    bot, client's catalog, «Остатки по местам» — and nothing of theirs is downloaded; their settings stay. The first one is never off."""
    try:
        return frozenset(r[0] for r in conn.execute("SELECT id FROM supplier WHERE off = 1 AND id != 1"))
    except sqlite3.OperationalError:                 # a base before the column: every supplier is on
        return frozenset()


def supplier_on(conn, supplier_id) -> bool:
    return supplier_id not in suppliers_off(conn)


def set_supplier_on(conn, supplier_id: int, on: bool, now: str, author: str) -> bool:
    """Switch a supplier on or off; nothing else of it changes (connection, 4tochki settings, exclusions, prices stay). The first supplier
    (WebMIM) cannot be switched off: every feed is built of it. Returns whether anything changed (a change goes into the journal)."""
    supplier = get_supplier(conn, supplier_id)
    if supplier is None:
        raise ValueError("Поставщик не найден.")
    if supplier_id == 1:
        raise ValueError("Основной поставщик (WebMIM) выключить нельзя: из него строятся все фиды.")
    if supplier_on(conn, supplier_id) == bool(on):
        return False
    conn.execute("UPDATE supplier SET off = ? WHERE id = ?", (0 if on else 1, supplier_id))
    store.write_audit(conn, now, author, "supplier_switched", {"supplier_id": supplier_id, "name": supplier["name"], "on": bool(on)})
    return True


def create_supplier(conn, name: str, now: str, author: str) -> int:
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise ValueError("Название поставщика: от 1 до 60 символов.")
    _ensure_first_supplier(conn)
    cur = conn.execute("INSERT INTO supplier (name, created) VALUES (?, ?)", (name, now))
    supplier_id = cur.lastrowid
    store.write_audit(conn, now, author, "supplier_created", {"supplier_id": supplier_id, "name": name})
    return supplier_id


def tochki_supplier_choices(conn) -> List[dict]:
    """Supplier rows that may hold the 4tochki positions: not the first one and without a WebMIM address of their own."""
    return [s for s in list_suppliers(conn) if s["id"] != 1 and not get_config(conn, "webmim", supplier_owner(s["id"])).get("base_url")]


def set_tochki_config(conn, login: str, supplier_id: Optional[int], now: str, author: str) -> None:
    """The 4tochki login and the supplier row its positions belong to. The switch «в фид» is kept as it is (the panel never sets it)."""
    if supplier_id is not None and supplier_id not in {s["id"] for s in tochki_supplier_choices(conn)}:
        raise ValueError("Этот поставщик не подходит для 4 точек: выберите поставщика без адреса WebMIM.")
    config = dict(get_config(conn, "tochki", 0), login=login)
    config["supplier_id"] = supplier_id
    if config != get_config(conn, "tochki", 0):
        set_config(conn, "tochki", 0, config, now, author)


def supplier_territory(conn, supplier_id: int, settings) -> str:
    """The supplier's territory: the first one uses the general setting, others their own."""
    if supplier_id == 1:
        return settings.territory_rn
    territory = str(get_config(conn, "webmim", supplier_owner(supplier_id)).get("territory_rn", "")).strip()
    if not territory:
        raise ValueError("У поставщика не задана территория выгрузки.")
    return territory


def create_account(conn, name: str, now: str, author: str) -> int:
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise ValueError("Имя аккаунта: от 1 до 60 символов.")
    cur = conn.execute(
        "INSERT INTO account (name, feed_token, live, created) VALUES (?,?,0,?)",
        (name, secrets.token_hex(16), now),
    )
    account_id = cur.lastrowid
    if account_id == PRIMARY_ACCOUNT:                                     # own tire photos: on for the primary account, the others opt in
        conn.execute("UPDATE account SET own_photos = 1 WHERE id = ?", (account_id,))
    store.write_audit(conn, now, author, "account_created", {"account_id": account_id, "name": name})
    return account_id


ACCOUNT_COLUMNS = "id, name, feed_token, live, created, description_template, chats_enabled, feed_enabled, feed_mode, chats_send"


def _account(row) -> dict:
    return {"id": row[0], "name": row[1], "feed_token": row[2], "live": row[3], "created": row[4],
            "description_template": row[5], "chats_enabled": row[6], "feed_enabled": row[7], "feed_mode": row[8], "chats_send": row[9]}


def list_accounts(conn) -> List[dict]:
    rows = conn.execute("SELECT %s FROM account ORDER BY id" % ACCOUNT_COLUMNS)
    return [_account(r) for r in rows]


def list_feed_accounts(conn) -> List[dict]:
    """Accounts whose feed we build and upload (an account that only reads messages is not among them)."""
    return [a for a in list_accounts(conn) if a["feed_enabled"]]


def list_chat_accounts(conn) -> List[dict]:
    return [a for a in list_accounts(conn) if a["chats_enabled"]]


def get_account(conn, account_id: int) -> Optional[dict]:
    row = conn.execute("SELECT %s FROM account WHERE id = ?" % ACCOUNT_COLUMNS, (account_id,)).fetchone()
    return _account(row) if row else None


def set_live(conn, account_id: int, live: bool, now: str, author: str) -> None:
    conn.execute("UPDATE account SET live = ? WHERE id = ?", (1 if live else 0, account_id))
    store.write_audit(conn, now, author, "account_live", {"account_id": account_id, "live": bool(live)})


def set_chats_send(conn, account_id: int, enabled: bool, now: str, author: str) -> None:
    """Whether replies to clients may be sent from the panel through this account (off until the owner has tried it on a test chat)."""
    conn.execute("UPDATE account SET chats_send = ? WHERE id = ?", (1 if enabled else 0, account_id))
    store.write_audit(conn, now, author, "account_chats_send", {"account_id": account_id, "enabled": bool(enabled)})


def set_modes(conn, account_id: int, chats: bool, feed: bool, now: str, author: str) -> None:
    """What the account is used for: its chats are read, its feed is built and uploaded (an account may do only the first)."""
    current = get_account(conn, account_id)
    if current is None:
        raise ValueError("Такого аккаунта нет.")
    if current["live"] and not feed:
        raise ValueError("Сначала выключите публикацию: иначе Авито продолжит брать устаревший фид.")
    if chats and not current["chats_enabled"]:
        conn.execute("DELETE FROM app_state WHERE key = ?", ("chats_baseline_%d" % account_id,))        # what was written while chats were off is the past
    conn.execute("UPDATE account SET chats_enabled = ?, feed_enabled = ? WHERE id = ?", (1 if chats else 0, 1 if feed else 0, account_id))
    if not chats:
        conn.execute("UPDATE account SET chats_send = 0 WHERE id = ?", (account_id,))          # no reading of chats, no sending either
    store.write_audit(conn, now, author, "account_modes", {"account_id": account_id, "chats": bool(chats), "feed": bool(feed)})


ADDRESS_ID = re.compile(r"^[0-9]{1,20}$")


def list_addresses(conn, account_id: int) -> List[dict]:
    rows = conn.execute(
        "SELECT name, address_id, enabled, share, address_text FROM avito_address WHERE account_id = ? ORDER BY position",
        (account_id,))
    return [{"name": r[0], "address_id": r[1], "enabled": bool(r[2]), "share": float(r[3]), "address_text": r[4] or ""}
            for r in rows]


def get_address_mode(conn, account_id: int) -> str:
    row = conn.execute("SELECT address_mode FROM account WHERE id = ?", (account_id,)).fetchone()
    return (row[0] if row else None) or "id"


def get_point_config(conn, account_id: int):
    row = conn.execute("SELECT point_mode, point_rest FROM account WHERE id = ?", (account_id,)).fetchone()
    return (row[0] or "percent", row[1]) if row else ("percent", None)


def _check_addresses(mode: str, rest: Optional[str], rows: List[dict], address_mode: str = "id") -> List[dict]:
    if address_mode not in ("id", "text"):
        raise ValueError("Способ передачи адреса: идентификатор или текст.")
    if mode not in ("percent", "count"):
        raise ValueError("Режим распределения: проценты или количество.")
    clean, seen = [], set()
    for row in rows:
        address_id = str(row["address_id"]).strip()
        name = str(row["name"]).strip()
        if not ADDRESS_ID.match(address_id):
            raise ValueError("Адрес «%s»: идентификатор Авито — число из цифр." % (name or address_id or "без названия"))
        if address_id in seen:
            raise ValueError("Идентификатор адреса %s указан повторно." % address_id)
        seen.add(address_id)
        share = row["share"]
        if not isinstance(share, (int, float)) or not math.isfinite(share) or share < 0 or (mode == "count" and share != int(share)):
            raise ValueError("Адрес «%s»: доля должна быть неотрицательным числом." % (name or address_id))
        clean.append({"name": name[:60] or address_id, "address_id": address_id,
                      "enabled": bool(row["enabled"]), "share": float(share),
                      "address_text": str(row.get("address_text", "")).strip()[:256]})
    enabled = [r for r in clean if r["enabled"]]
    if not enabled:
        raise ValueError("Нужен хотя бы один включённый адрес.")
    if address_mode == "text" and any(not r["address_text"] for r in enabled):
        raise ValueError("В режиме «адрес текстом» у каждого включённого адреса нужен полный адрес.")
    if mode == "percent" and abs(sum(r["share"] for r in enabled) - 100) > 0.01:
        raise ValueError("Доли включённых адресов в процентах должны давать в сумме 100.")
    if mode == "count" and rest is not None and rest not in {r["address_id"] for r in enabled}:
        raise ValueError("Адрес «остаток» должен быть среди включённых.")
    return clean


def save_addresses(
    conn, account_id: int, mode: str, rest: Optional[str], rows: List[dict], now: str, author: str,
    address_mode: str = "id",
) -> None:
    clean = _check_addresses(mode, rest or None, rows, address_mode)
    with conn:
        conn.execute("DELETE FROM avito_address WHERE account_id = ?", (account_id,))
        for position, row in enumerate(clean):
            conn.execute(
                "INSERT INTO avito_address (account_id, position, name, address_id, enabled, share, address_text) VALUES (?,?,?,?,?,?,?)",
                (account_id, position, row["name"], row["address_id"], 1 if row["enabled"] else 0, row["share"],
                 row["address_text"]))
        conn.execute("UPDATE account SET point_mode = ?, point_rest = ?, address_mode = ? WHERE id = ?",
                     (mode, rest or None, address_mode, account_id))
    store.write_audit(conn, now, author, "account_addresses", {
        "account_id": account_id, "mode": mode, "rest": rest or None, "address_mode": address_mode,
        "addresses": [[r["address_id"], r["enabled"], r["share"]] for r in clean]})


def list_point_rules(conn, account_id: int) -> List[dict]:
    rows = conn.execute(
        "SELECT brand_key, season, address_id FROM point_rule WHERE account_id = ? ORDER BY brand_key, season", (account_id,))
    return [{"brand_key": r[0], "season": r[1], "address_id": r[2]} for r in rows]


def set_point_rule(conn, account_id: int, brand_key: str, season: str, address_id: str, now: str, author: str) -> None:
    if address_id not in {r["address_id"] for r in list_addresses(conn, account_id) if r["enabled"]}:
        raise ValueError("Адрес %s не найден среди включённых адресов этого аккаунта." % address_id)
    conn.execute("INSERT OR REPLACE INTO point_rule (account_id, brand_key, season, address_id) VALUES (?,?,?,?)",
                 (account_id, brand_key, season, address_id))
    store.write_audit(conn, now, author, "point_rule", {
        "account_id": account_id, "brand": brand_key, "season": season, "address_id": address_id})


def clear_point_rule(conn, account_id: int, brand_key: str, season: str, now: str, author: str) -> None:
    conn.execute("DELETE FROM point_rule WHERE account_id = ? AND brand_key = ? AND season = ?",
                 (account_id, brand_key, season))
    store.write_audit(conn, now, author, "point_rule", {
        "account_id": account_id, "brand": brand_key, "season": season, "address_id": None})


def get_account_pricing(conn, account_id: int) -> dict:
    """«delta»: the account's correction «ко всем брендам» in force today («Каналы продаж», channels.py); «min_stock»: its own threshold."""
    from . import channels
    row = conn.execute("SELECT min_stock FROM account WHERE id = ?", (account_id,)).fetchone()
    delta = channels.marks_on(conn, channels.avito(account_id)).get(channels.ALL, 0.0)
    return {"delta": float(delta), "min_stock": row[0]} if row else {"delta": 0.0, "min_stock": None}


def set_account_pricing(conn, account_id: int, delta, min_stock, now: str, author: str) -> None:
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or not math.isfinite(delta) or not -10 <= delta <= 10:
        raise ValueError("Поправка к проценту: число от −10 до +10 процентных пунктов.")
    if min_stock is not None and (isinstance(min_stock, bool) or not isinstance(min_stock, int) or not 1 <= min_stock <= 1000):
        raise ValueError("Порог остатка: целое число от 1 до 1000 или пусто (общий).")
    from . import channels
    conn.execute("UPDATE account SET min_stock = ? WHERE id = ?", (min_stock, account_id))
    channels.set_marks(conn, channels.avito(account_id), {channels.ALL: float(delta)}, "", channels.moscow_day(), now, author)
    store.write_audit(conn, now, author, "account_pricing", {"account_id": account_id, "delta": float(delta), "min_stock": min_stock})


def account_own_photos(conn, account_id: int) -> bool:
    """Whether this account's feed gets our own tire photos (owner's choice per account)."""
    row = conn.execute("SELECT own_photos FROM account WHERE id = ?", (account_id,)).fetchone()
    return bool(row and row[0])


def set_account_own_photos(conn, account_id: int, on: bool, now: str, author: str) -> None:
    conn.execute("UPDATE account SET own_photos = ? WHERE id = ?", (int(bool(on)), account_id))
    store.write_audit(conn, now, author, "account_own_photos", {"account_id": account_id, "on": bool(on)})


def _clean_brand(text: str) -> str:
    """The brand as the pricing rules key it: upper case, one space, no supplier prefix («S2:KUMHO» is KUMHO), a Russian name read as the Latin one."""
    from .description import BRAND_RU
    text = re.sub(r"^[A-Za-z0-9]+:", "", str(text or "").strip())
    clean = " ".join(text.upper().split())
    for latin, russian in BRAND_RU.items():
        if clean == " ".join(russian.upper().split()):
            return " ".join(latin.upper().split())
    return clean


def known_brands(settings) -> list:
    """The brands that have a price rule (the markup of a brand without a rule would do nothing)."""
    return sorted({_clean_brand(key[0]) for key in settings.pricing})


def get_brand_deltas(conn, account_id: int) -> dict:
    """{BRAND KEY: percentage points} added to the account's markup of that brand (on top of the account's general delta): «весь бренд»
    of «Каналы продаж» in force today (channels.py)."""
    from . import channels
    return {b: v for (b, s, z), v in channels.marks_on(conn, channels.avito(account_id)).items() if b != "*" and s == "*" and z == "*"}


def parse_brand_deltas(text: str) -> dict:
    """«Kumho: 1.5» or «KUMHO = -2» per line; an empty line is skipped, a zero value removes the brand."""
    out: dict = {}
    for number, line in enumerate(str(text or "").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        found = re.fullmatch(r"(.+?)\s*[:=]\s*([+\-−]?\s*\d+(?:[.,]\d+)?)", line)
        if not found:
            raise ValueError("Строка %d: ожидается «Бренд: число», например «Kumho: 1.5»." % number)
        brand = _clean_brand(found.group(1))
        value = float(found.group(2).replace("−", "-").replace(",", ".").replace(" ", ""))
        if not math.isfinite(value) or not -10 <= value <= 10:
            raise ValueError("Строка %d: поправка бренда от −10 до +10 процентных пунктов." % number)
        out[brand] = value
    return out


def set_brand_deltas(conn, account_id: int, deltas: dict, now: str, author: str) -> None:
    """Write «весь бренд» of «Каналы продаж» at once (a brand left out goes back to the general); the config «brand_delta» too."""
    from . import channels
    config = get_config(conn, "avito", account_id)
    clean = {_clean_brand(k): float(v) for k, v in deltas.items() if float(v) != 0.0}
    if clean:
        config["brand_delta"] = clean
    else:
        config.pop("brand_delta", None)
    set_config(conn, "avito", account_id, config, now, author)
    wanted = {(b, "*", "*"): 0.0 for b in get_brand_deltas(conn, account_id)}
    wanted.update({(b, "*", "*"): v for b, v in clean.items()})
    channels.set_marks(conn, channels.avito(account_id), wanted, "", channels.moscow_day(), now, author)


def get_photo_style(conn, account_id: int) -> dict:
    return dict(get_config(conn, "avito", account_id).get("photo_style") or {})


def set_photo_style(conn, account_id: int, raw: dict, now: str, author: str) -> dict:
    from . import photo_style
    style = photo_style.normalize(raw)
    config = get_config(conn, "avito", account_id)
    if style:
        config["photo_style"] = style
    else:
        config.pop("photo_style", None)
    set_config(conn, "avito", account_id, config, now, author)
    return style


def get_title_template(conn, account_id: int) -> str:
    return str(get_config(conn, "avito", account_id).get("title_template") or "")


def set_title_template(conn, account_id: int, template: str, now: str, author: str) -> None:
    from .feed import validate_title_template
    template = " ".join(str(template or "").split())
    errors = validate_title_template(template) if template else []
    if errors:
        raise ValueError("; ".join(errors))
    config = get_config(conn, "avito", account_id)
    if template:
        config["title_template"] = template
    else:
        config.pop("title_template", None)
    set_config(conn, "avito", account_id, config, now, author)


def get_photo_base(conn, account_id: int) -> str:
    return str(get_config(conn, "avito", account_id).get("photo_base") or "")


def set_photo_base(conn, account_id: int, base: str, now: str, author: str) -> None:
    base = str(base or "").strip().rstrip("/")
    if base and not re.fullmatch(r"https://[A-Za-z0-9.\-]+(:\d+)?(/[A-Za-z0-9._~\-/]*)?", base):
        raise ValueError("Адрес для фото: https://домен или https://домен/путь, без пробелов и параметров.")
    config = get_config(conn, "avito", account_id)
    if base:
        config["photo_base"] = base
    else:
        config.pop("photo_base", None)
    set_config(conn, "avito", account_id, config, now, author)


def _file_phone(conn, account_id: int) -> str:
    """The phone of the first ad of a mirrored file (the owner chose to keep it); empty when the account carries no file."""
    row = conn.execute("SELECT raw FROM imported_ad WHERE account_id = ? ORDER BY position LIMIT 1", (account_id,)).fetchone()
    if row is None or get_avito_identity(conn, account_id)["phone_source"] != "file":
        return ""
    import xml.etree.ElementTree as ET
    try:
        return (ET.fromstring(row[0]).findtext("ContactPhone") or "").strip()
    except ET.ParseError:
        return ""


def effective_settings(conn, account_id: int, settings, account_brands: bool = True):
    """General settings with this account's own addresses, phone, price delta, stock threshold, own prices of positions and brands.
    `account_brands`: «Что выгружать» of the channel («Каналы продаж», channels.py: its brands join the excluded ones, its other blocks
    channel_off); False for the general views that only take the first account's prices (catalog, economics, orders), so a brand one feed does not carry stays there."""
    pricing = get_account_pricing(conn, account_id)
    changes = {}
    identity = get_avito_identity(conn, account_id)
    phone = identity["phone"] if identity["phone_source"] == "cabinet" else ""
    if phone:                                                      # the ads carry the phone of the cabinet they are published in
        changes["contact_phone"] = phone
    elif account_id != PRIMARY_ACCOUNT:                            # the owner's general number belongs to the primary account only
        changes["contact_phone"] = _file_phone(conn, account_id)
    from . import channels                      # «Каналы продаж» (2026-12-07): the corrections of this channel in force today, ±10 points
    marks = channels.marks_on(conn, channels.avito(account_id))
    if marks:
        changes["pricing"] = channels.priced(settings, marks).pricing
    if pricing["min_stock"] is not None:
        changes["min_stock"] = pricing["min_stock"]
    if account_brands:                          # «Что выгружать» of the channel (its «Бренды» and the other blocks); none: the same object
        narrowed = channels.narrowed(settings, channels.offs(conn, channels.avito(account_id)))
        if narrowed is not settings:
            changes["excluded_brands"] = narrowed.excluded_brands
            changes["channel_off"] = narrowed.channel_off
            if narrowed.enabled != settings.enabled:    # «Сезоны → Своё» of the channel (2026-12-16): its added seasons
                changes["enabled"] = narrowed.enabled
    prefix = "%d:" % account_id
    own = {key[len(prefix):]: value for key, value in settings.price_overrides.items() if key.startswith(prefix)}
    if own or settings.own_prices:                                 # only this account's own prices, never another's
        changes["own_prices"] = own
    enabled = [r for r in list_addresses(conn, account_id) if r["enabled"]]
    if enabled:
        mode, rest = get_point_config(conn, account_id)
        changes.update(
            point_mode=mode, point_rest=rest, point_values={r["address_id"]: r["share"] for r in enabled},
            point_text=({r["address_id"]: r["address_text"] for r in enabled} if get_address_mode(conn, account_id) == "text" else {}))
    result = dataclasses.replace(settings, **changes) if changes else settings
    if account_brands:                          # own brands of the channel (2026-12-08): only its feed; none: the same object
        result = channels.with_own(result, channels.own_on(conn, channels.avito(account_id)), general=settings)
    return result


def set_description_template(conn, account_id: int, template: Optional[str], now: str, author: str) -> None:
    conn.execute("UPDATE account SET description_template = ? WHERE id = ?", (template, account_id))
    store.write_audit(conn, now, author, "description_template_set", {
        "account_id": account_id, "length": len(template) if template else 0, "default": template is None})


def set_config(conn, kind: str, owner_id: int, config: dict, now: str, author: str) -> None:
    conn.execute(
        "INSERT INTO connection (kind, owner_id, config) VALUES (?,?,?) "
        "ON CONFLICT(kind, owner_id) DO UPDATE SET config = excluded.config",
        (kind, owner_id, json.dumps(config, ensure_ascii=False)),
    )
    store.write_audit(conn, now, author, "connection_config", {"kind": kind, "owner_id": owner_id})


def normalize_phone(raw) -> str:
    """A phone the way the feed writes it, +7XXXXXXXXXX; empty when it is not a Russian mobile or city number."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    return "+7" + digits if len(digits) == 10 else ""


def format_phone(raw) -> str:
    """+7 900 000-00-11 for a phone that normalizes; the text as it is otherwise."""
    phone = normalize_phone(raw)
    if not phone:
        return str(raw or "")
    d = phone[2:]
    return "+7 %s %s-%s-%s" % (d[:3], d[3:6], d[6:8], d[8:])


def set_avito_identity(conn, account_id: int, user_id, name, phone=None, phones=None) -> None:
    """Remember whose cabinet the keys open; `phone` (the cabinet's main number, as Avito gives it) is kept only when it is a real number and the
    owner has not pinned another one of the cabinet's numbers; `phones` is the whole list of the cabinet.
    A check decides a pin (the team lead 2026-10-23): the pinned number is in the cabinet's list — it stays (the same keys pasted again); it is
    not, or there is none — the pin goes and the main number (else the only one) goes into the ads. A list Avito did not give (empty) proves
    nothing: the pin stays, after new keys only for the same cabinet (its id). Without a list at all (the chats' tick) a pin is decided by
    nothing but the cabinet's id: the same cabinet after new keys gets its pinned number back, otherwise the pin is left for the check."""
    config = get_config(conn, "avito", account_id)
    config["avito_user_id"], config["avito_name"] = user_id, name
    main = normalize_phone(phone)
    if phones is not None:
        config["avito_phones"] = [p for p in (normalize_phone(x) for x in phones) if p]
        if not main and len(config["avito_phones"]) == 1:
            main = config["avito_phones"][0]
    if config.get("phone_pinned"):
        kept = bool(config.get("avito_phone"))                # no new keys since: the number is the cabinet's own
        pinned = config.get("avito_phone") or config.get("pinned_phone") or ""
        same = bool(config.get("pinned_phone")) and str(config.get("pinned_user")) == str(user_id)
        if phones is None:
            if not kept and same:                            # the same keys again, seen by the chats' tick: the pinned number is back
                config["avito_phone"] = pinned
                config.pop("pinned_phone", None)
                config.pop("pinned_user", None)
        else:
            known = config["avito_phones"]
            if pinned and (pinned in known if known else kept or same):
                config["avito_phone"] = pinned
            elif main:
                config.pop("phone_pinned", None)
            config.pop("pinned_phone", None)
            config.pop("pinned_user", None)
    if main and not config.get("phone_pinned"):
        config["avito_phone"] = main
    conn.execute(
        "INSERT INTO connection (kind, owner_id, config) VALUES ('avito', ?, ?) "
        "ON CONFLICT(kind, owner_id) DO UPDATE SET config = excluded.config",
        (account_id, json.dumps(config, ensure_ascii=False)))
    conn.commit()


def get_avito_identity(conn, account_id: int) -> dict:
    """`phone_source`: «cabinet» (the cabinet's own number goes into the ads) or «file» (the owner chose to keep the phone of a mirrored file)."""
    config = get_config(conn, "avito", account_id)
    account = get_account(conn, account_id)
    mirror = account is not None and account.get("feed_mode") == "mirror"
    source = "file" if config.get("phone_source") == "file" and mirror else "cabinet"      # «from the file» means something only for a mirrored file
    return {"id": config.get("avito_user_id"), "name": config.get("avito_name"), "phone": config.get("avito_phone") or "", "phone_source": source,
            "phones": list(config.get("avito_phones") or []), "pinned": bool(config.get("phone_pinned"))}


CONTACT_NAME_MAX = 40


def get_contact_name(conn, account_id: int) -> str:
    """The contact person's name that goes into `ManagerName` of this account's ads (empty: the element is not written)."""
    return str(get_config(conn, "avito", account_id).get("contact_name") or "")


def set_contact_name(conn, account_id: int, name: str, now: str, author: str) -> None:
    name = " ".join(str(name or "").split())
    if len(name) > CONTACT_NAME_MAX:
        raise ValueError("Имя контактного лица: не длиннее %d знаков." % CONTACT_NAME_MAX)
    if any(ord(ch) < 32 for ch in name) or "<" in name or ">" in name:
        raise ValueError("Имя контактного лица: только буквы, цифры и обычные знаки.")
    config = get_config(conn, "avito", account_id)
    if name:
        config["contact_name"] = name
    else:
        config.pop("contact_name", None)
    set_config(conn, "avito", account_id, config, now, author)


SHEET_LABEL_MAX = 40


def get_sheet_label(conn, account_id: int) -> str:
    """«Подпись в таблице заказов» (the owner 2026-11-02): what the column «Аккаунт» of the Google table says for this account's orders
    whose responsible has no label of its own (order_sheet.account_label); both empty: the column stays empty."""
    return str(get_config(conn, "avito", account_id).get("sheet_label") or "")


def check_sheet_label(label) -> str:
    """The label as it is kept (an account's and a person's, users.set_sheet_label); ValueError: not one the table may take."""
    label = " ".join(str(label or "").split())
    if len(label) > SHEET_LABEL_MAX:
        raise ValueError("Подпись в таблице заказов: не длиннее %d знаков." % SHEET_LABEL_MAX)
    if any(ord(ch) < 32 for ch in label) or label.startswith("="):
        raise ValueError("Подпись в таблице заказов: обычный текст, без «=» в начале.")
    return label


def set_sheet_label(conn, account_id: int, label: str, now: str, author: str) -> None:
    label = check_sheet_label(label)
    config = get_config(conn, "avito", account_id)
    if label:
        config["sheet_label"] = label
    else:
        config.pop("sheet_label", None)
    set_config(conn, "avito", account_id, config, now, author)


def get_problems_to(conn, account_id: int) -> str:
    """«Кому сообщать о проблемах аккаунта» (the owner 2026-11-03): the login that alone sees what Avito says about this account's ads
    («пополнить аванс», «не принял»); '' = everybody with the right, as before."""
    return str(get_config(conn, "avito", account_id).get("problems_to") or "")


def set_problems_to(conn, account_id: int, login: str, staff: List[str], now: str, author: str) -> None:
    """Save «Кому сообщать о проблемах аккаунта»: one of `staff` (the people of the panel, never a client nor a point) or '' (everybody)."""
    login = str(login or "").strip()
    if login and login not in staff:
        raise ValueError("Кому сообщать о проблемах аккаунта: выберите сотрудника из списка (не клиента и не точку).")
    config = get_config(conn, "avito", account_id)
    if login:
        config["problems_to"] = login
    else:
        config.pop("problems_to", None)
    set_config(conn, "avito", account_id, config, now, author)


def get_responsible(conn, account_id: int) -> str:
    """«Ответственный» of the account (the owner 2026-10-29): who answers for its new orders (a chat, a call, by hand); '' = as before."""
    return str(get_config(conn, "avito", account_id).get("responsible") or "")


def set_responsible(conn, account_id: int, login: str, staff: List[str], now: str, author: str) -> None:
    """Save «Ответственный» of the account: one of `staff` (the people of the panel, never a client nor a point) or '' (none)."""
    login = str(login or "").strip()
    if login and login not in staff:
        raise ValueError("Ответственный: выберите сотрудника из списка (не клиента и не точку).")
    config = get_config(conn, "avito", account_id)
    config.pop("responsible_shared", None)
    if login:
        config["responsible"] = login
        if conn.execute("SELECT 1 FROM panel_user WHERE login = ?", (login,)).fetchone() is None:
            config["responsible_shared"] = True             # the shared owner of the panel (no row of panel_user)
    else:
        config.pop("responsible", None)
    set_config(conn, "avito", account_id, config, now, author)


def _usable_responsible(conn, login: str, shared: bool = False) -> bool:
    """A person of the panel who still may answer for orders: not switched off, not a client, not a point; the shared owner (no row) only when
    it was saved as such — a person deleted since is not given any more."""
    row = conn.execute("SELECT r.role, r.active FROM panel_user u LEFT JOIN panel_user_role r ON r.login = u.login WHERE u.login = ?", (login,)).fetchone()
    if row is None:
        return shared
    role, active = row[0] or "owner", 1 if row[1] is None else row[1]
    return bool(active) and role not in ("client", "point")


def account_responsible(conn, account_id) -> str:
    """The responsible of the account for a new order ('' none, or the person is switched off / became a client or a point)."""
    if account_id is None:
        return ""
    login = get_responsible(conn, int(account_id))
    shared = bool(get_config(conn, "avito", int(account_id)).get("responsible_shared"))
    return login if login and _usable_responsible(conn, login, shared) else ""


def responsible_accounts(conn, login: str) -> List[int]:
    """The accounts whose «Ответственный» is `login` (the default of «Чаты», the owner 2026-10-29)."""
    return [a["id"] for a in list_accounts(conn) if login and get_responsible(conn, a["id"]) == login]


def chats_default_account(conn, login: str) -> Optional[int]:
    """The account «Чаты» opens with for `login` when none is asked: the one with chats whose «Ответственный» the person is; several or none:
    None (all of them, as before)."""
    enabled = {a["id"] for a in list_accounts(conn) if a["chats_enabled"]}
    found = [a for a in responsible_accounts(conn, login) if a in enabled]
    return found[0] if len(found) == 1 else None


def pin_phone(conn, account_id: int, phone: str, now: str, author: str) -> None:
    """The owner chooses which of the cabinet's numbers goes into the ads; a later connection check does not replace it. An empty value unpins."""
    config = get_config(conn, "avito", account_id)
    if not phone:
        for key in ("phone_pinned", "pinned_phone", "pinned_user"):
            config.pop(key, None)
        set_config(conn, "avito", account_id, config, now, author)
        return
    number = normalize_phone(phone)
    known = config.get("avito_phones") or []
    if not number:
        raise ValueError("Номер телефона не распознан.")
    if not config.get("avito_user_id"):                      # new keys: the cabinet is not read yet, a number of the old one must not be pinned
        raise ValueError("Сначала нажмите «Проверить подключение»: номера кабинета Авито ещё не прочитаны.")
    if not known:                                            # the chats' tick gives no list: the page offers no choice, a hand-made POST pins nothing
        raise ValueError("Список номеров кабинета пуст: нажмите «Проверить подключение». Если Авито не даёт номера и после неё, "
                         "в объявлениях основной номер кабинета.")
    if number not in known:
        raise ValueError("Этого номера нет среди номеров кабинета Авито.")
    config["avito_phone"], config["phone_pinned"] = number, True
    set_config(conn, "avito", account_id, config, now, author)


def set_phone_source(conn, account_id: int, source: str, now: str, author: str) -> None:
    if source not in ("cabinet", "file"):
        raise ValueError("Источник телефона: кабинет или файл.")
    config = get_config(conn, "avito", account_id)
    config["phone_source"] = source
    set_config(conn, "avito", account_id, config, now, author)


NO_CABINET_ID = "в ответе нет Id кабинета"


def cabinet_user_id(conn, client, account_id: int, retry: bool = True):
    """The Avito user id of the account's cabinet: the one recorded at the connection check, otherwise asked once and remembered
    (chats and statistics run every minute and must not ask Avito who we are each time). An answer without the id is Avito's odd answer
    (AvitoError): its callers treat it as one, nothing is remembered."""
    known = get_avito_identity(conn, account_id)["id"]
    if known:
        return known
    me = client.get_self() if retry else client.get_self(retry=False)
    if not me.get("id"):                                     # a 200 without the id: no request may go to /accounts/None/
        from .avito import AvitoError
        raise AvitoError(200, None, NO_CABINET_ID)
    set_avito_identity(conn, account_id, me["id"], me.get("name"), me.get("phone"))
    return me["id"]


def forget_identity(conn, account_id: int) -> None:
    """New keys may open another cabinet: its id, name and phone are read again at the next check (no number goes into the ads until then).
    A pinned number is put aside: the check keeps it when the cabinet still has it (set_avito_identity)."""
    config = get_config(conn, "avito", account_id)
    if config.get("phone_pinned") and config.get("avito_phone"):
        config["pinned_phone"], config["pinned_user"] = config["avito_phone"], config.get("avito_user_id")
    for key in ("avito_user_id", "avito_name", "avito_phone", "avito_phones"):      # the old cabinet's list must not let its number be pinned
        config.pop(key, None)
    if config or conn.execute("SELECT 1 FROM connection WHERE kind = 'avito' AND owner_id = ?", (account_id,)).fetchone():
        conn.execute("INSERT INTO connection (kind, owner_id, config) VALUES ('avito', ?, ?) "
                     "ON CONFLICT(kind, owner_id) DO UPDATE SET config = excluded.config", (account_id, json.dumps(config, ensure_ascii=False)))
        conn.commit()


TIRE_TYPES = ("Зимние шипованные", "Зимние нешипованные", "Летние", "Всесезонные")


def get_excluded_types(conn, account_id: int) -> list:
    """The tire types (`TireType` values) the owner left out of this account's feed."""
    return [t for t in get_config(conn, "avito", account_id).get("exclude_tire_types", []) if t in TIRE_TYPES]


def set_excluded_types(conn, account_id: int, types, now: str, author: str) -> None:
    types = [t for t in dict.fromkeys(types or [])]
    bad = [t for t in types if t not in TIRE_TYPES]
    if bad:
        raise ValueError("Неизвестный тип шин: %s." % ", ".join(bad))
    config = get_config(conn, "avito", account_id)
    config["exclude_tire_types"] = types
    set_config(conn, "avito", account_id, config, now, author)


PRIMARY_ACCOUNT = 1                  # the first account keeps the plain Ids of the positions; the others get their own


def photo_address(conn, account_id: int) -> str:
    """The address the account's photo links start with: its own address of photos, else ours; "" when there is none."""
    return (get_photo_base(conn, account_id) or store.get_state(conn, "public_base") or "").strip().rstrip("/")


def feed_style(conn, account_id: int):
    """(Id suffix, photo link prefix) of an account's own feed. Accounts must not repeat Ids, and the photo link of every account is its own
    (`<public address>/img/<feed token>/`); without a public address the supplier's link stays."""
    suffix = "" if account_id == PRIMARY_ACCOUNT else "_a%d" % account_id
    base = photo_address(conn, account_id)
    account = get_account(conn, account_id)
    prefix = "%s/img/%s/" % (base, account["feed_token"]) if base and account else ""
    return suffix, prefix


def has_avito_keys(conn, account_id: int) -> bool:
    """The account has been connected to Avito: its client id is stored (nothing is decrypted)."""
    row = conn.execute("SELECT 1 FROM secret WHERE kind = 'avito' AND owner_id = ? AND name = 'client_id'", (account_id,)).fetchone()
    return row is not None


def card_view(conn, account: dict) -> dict:
    """The head of an Avito account's card in the one look of the cards (_entity.html), a dict ready to be JSON (no token, no key in it)."""
    identity = get_avito_identity(conn, account["id"])
    if not account["feed_enabled"]:
        status = {"text": "Фид не выгружается", "tone": "neutral"}
    else:
        status = {"text": "Публикация включена", "tone": "ok"} if account["live"] else {"text": "Публикация выключена", "tone": "warn"}
    return {"type": "account", "kind": "Аккаунт Авито", "ref": "№%d" % account["id"], "title": display_name(conn, account["id"]), "status": status,
            "crumbs": [{"label": "Подключения", "href": "/connections"}, {"label": "Аккаунты Авито", "href": "/connections/avito"},
                       {"label": display_name(conn, account["id"])}],
            "fields": [{"label": "ID кабинета", "value": identity["id"], "mono": True}, {"label": "Имя в кабинете", "value": identity["name"]},
                       {"label": "Телефон в объявлениях", "value": identity["phone"] or "появится после «Проверить подключение»",
                        "fmt": "phone" if identity["phone"] else None},
                       {"label": "Внутреннее название", "value": account["name"]},
                       {"label": "Фид", "value": "перенос чужого файла" if account["feed_mode"] == "mirror" else "своя сборка"},
                       {"label": "Чаты", "value": ("читаются и отправляются" if account["chats_send"] else "только читаются") if account["chats_enabled"] else "выключены"}]}


def display_name(conn, account_id: int) -> str:
    """How an account is shown: the name of its Avito cabinet once read (the owner 2026-10-30: «Шины СПб», not «ID …»), else the name given on
    creation, else its Avito id. The number, where a page needs it, stands beside the name (routes_connections._tab_label)."""
    identity = get_avito_identity(conn, account_id)
    if identity["name"] and str(identity["name"]).strip():
        return " ".join(str(identity["name"]).split())
    account = get_account(conn, account_id)
    if account and account["name"]:
        return account["name"]
    return "ID %s" % identity["id"] if identity["id"] else str(account_id)


def avito_names(conn) -> set:
    """The names of the Avito cabinets read (display_name shows them): a point never reads them (orders.without_account_names)."""
    out = set()
    for (config,) in conn.execute("SELECT config FROM connection WHERE kind = 'avito'"):
        try:
            name = json.loads(config or "{}").get("avito_name")
        except ValueError:
            continue
        if name and str(name).strip():
            out.add(" ".join(str(name).split()))
    return out


def get_config(conn, kind: str, owner_id: int) -> dict:
    row = conn.execute("SELECT config FROM connection WHERE kind = ? AND owner_id = ?", (kind, owner_id)).fetchone()
    return json.loads(row[0]) if row else {}


def set_secret(conn, box: Optional[SecretBox], kind: str, owner_id: int, name: str, value: str, now: str, author: str) -> None:
    if box is None:
        raise SecretKeyError("master key is not available")
    value = value.strip()
    if not value:
        raise ValueError("Пустое значение секрета не сохраняется.")
    conn.execute(
        "INSERT INTO secret (kind, owner_id, name, ciphertext, updated) VALUES (?,?,?,?,?) "
        "ON CONFLICT(kind, owner_id, name) DO UPDATE SET ciphertext = excluded.ciphertext, updated = excluded.updated",
        (kind, owner_id, name, box.encrypt(value), now),
    )
    store.write_audit(conn, now, author, "secret_set", {"kind": kind, "owner_id": owner_id, "name": name})


def clear_secrets(conn, kind: str, owner_id: int, now: str, author: str) -> None:
    conn.execute("DELETE FROM secret WHERE kind = ? AND owner_id = ?", (kind, owner_id))
    store.write_audit(conn, now, author, "secrets_cleared", {"kind": kind, "owner_id": owner_id})


def get_secret(conn, box: Optional[SecretBox], kind: str, owner_id: int, name: str) -> Optional[str]:
    if box is None:
        raise SecretKeyError("master key is not available")
    row = conn.execute(
        "SELECT ciphertext FROM secret WHERE kind = ? AND owner_id = ? AND name = ?", (kind, owner_id, name)
    ).fetchone()
    return box.decrypt(row[0]) if row else None


def secret_status(conn, box: Optional[SecretBox], kind: str, owner_id: int) -> Dict[str, dict]:
    result: Dict[str, dict] = {}
    rows = conn.execute(
        "SELECT name, ciphertext, updated FROM secret WHERE kind = ? AND owner_id = ? ORDER BY name", (kind, owner_id)
    )
    for name, ciphertext, updated in rows:
        readable, shown = False, ""
        if box is not None:
            try:
                shown = mask(name, box.decrypt(ciphertext))
                readable = True
            except SecretKeyError:
                shown = ""
        result[name] = {"updated": updated, "mask": shown, "readable": readable}
    return result


def record_check(conn, kind: str, owner_id: int, ok: bool, message: str, now: str) -> None:
    status = ("ok: " if ok else "error: ") + message[:STATUS_LIMIT]
    conn.execute(
        "INSERT INTO connection (kind, owner_id, last_check_at, last_check_status) VALUES (?,?,?,?) "
        "ON CONFLICT(kind, owner_id) DO UPDATE SET last_check_at = excluded.last_check_at, "
        "last_check_status = excluded.last_check_status",
        (kind, owner_id, now, status),
    )
    conn.commit()


def get_check(conn, kind: str, owner_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT last_check_at, last_check_status FROM connection WHERE kind = ? AND owner_id = ?", (kind, owner_id)
    ).fetchone()
    if not row or row[0] is None:
        return None
    return {"at": row[0], "status": row[1]}


def check_allowed(conn, kind: str, owner_id: int, now: str, seconds: int = CHECK_INTERVAL_SECONDS) -> bool:
    check = get_check(conn, kind, owner_id)
    if check is None:
        return True
    elapsed = (datetime.fromisoformat(now) - datetime.fromisoformat(check["at"])).total_seconds()
    return elapsed >= seconds
