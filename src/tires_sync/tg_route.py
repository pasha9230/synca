"""The way to Telegram (the owner 2026-12-09): from the server api.telegram.org does not answer (blocked), so every call of the panel to
Telegram — the bot-seller (bot_telegram.py) and the notifications (notify.py: the owner's alerts, the people's chats, the inbox) — may go
through a relay (a «Bot API proxy»: the same /bot<token>/<method> and /file/bot<token>/<path> on another https address, e.g. a Cloudflare
Worker the owner makes himself) and/or an HTTP(S) proxy. Both are set in «Подключения → Боты» and kept encrypted (the panel's secrets,
kind «tg_route»): a relay address may carry its own secret path, a proxy its password. Nothing set: api.telegram.org directly, as before.

A SOCKS proxy is not supported: the standard library has none and no new dependency is added; an HTTP(S) proxy or a relay is used.

Every process (the panel's workers, the commands of the timers) reads the settings itself: bind(db, box) at start (with reliability.bind),
then current() reads them from the base at most once a minute, so a change in the panel reaches the timers without a restart."""
from __future__ import annotations

import http.client
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Optional, Tuple
from urllib.parse import urlsplit

from . import store
from .secretbox import SecretKeyError

KIND = "tg_route"
DEFAULT = "https://api.telegram.org"
USER_AGENT = "TiresSync/1.0"           # Cloudflare refuses urllib's own «Python-urllib/3.x» (403 on a Worker relay, 2026-12-09)
TTL = 60.0
MAX_BODY = 25 * 1024 * 1024
_HOST = re.compile(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

_BOUND: Optional[Tuple[str, Callable]] = None
_cache: Tuple[float, dict] = (0.0, {})


def bind(db_path, box_of: Callable) -> None:
    """The base and the key box of this process (called once at start by the panel and by the command)."""
    global _BOUND, _cache
    _BOUND = (str(db_path), box_of) if db_path else None
    _cache = (0.0, {})


def _secret(conn, box, name: str) -> str:
    if box is None:
        return ""
    row = conn.execute("SELECT ciphertext FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (KIND, name)).fetchone()
    if not row:
        return ""
    try:
        return box.decrypt(row[0])
    except SecretKeyError:
        return ""


def settings(conn, box) -> dict:
    """{"base": the relay ('' — none), "proxy": the proxy ('' — none)}."""
    return {"base": _secret(conn, box, "base"), "proxy": _secret(conn, box, "proxy")}


def clean_base(value: str) -> str:
    """A relay: https://host[/path], no query nor a password in it; '' — none."""
    value = str(value or "").strip().rstrip("/")
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme != "https" or not _HOST.match(parts.hostname or "") or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("Адрес ретранслятора: https://имя-сервера (можно с путём), без «?» и «#».")
    if (parts.hostname or "").lower() == "api.telegram.org":
        return ""
    return value


def clean_proxy(value: str) -> str:
    """An HTTP(S) proxy: http(s)://[login:password@]host:port; '' — none. SOCKS is refused with a plain reason."""
    value = str(value or "").strip()
    if not value:
        return ""
    parts = urlsplit(value)
    if parts.scheme.startswith("socks"):
        raise ValueError("SOCKS-прокси панель не поддерживает: нужен HTTP(S)-прокси или ретранслятор.")
    try:
        port = parts.port
    except ValueError:
        port = None
    if parts.scheme == "https":
        raise ValueError("Прокси: адрес вида http://… (связь с самим прокси идёт без шифрования; запросы к Telegram внутри — по https).")
    if parts.scheme != "http" or not parts.hostname or not port or parts.path not in ("", "/") or parts.query:
        raise ValueError("Прокси: http://адрес:порт или http://логин:пароль@адрес:порт.")
    return value.rstrip("/")


def save(conn, box, base: Optional[str], proxy: Optional[str], now: str, author: str) -> dict:
    """Save both: None keeps a value as it is, '' removes it; the journal says what changed, never the values."""
    if box is None:
        raise SecretKeyError("master key is not available")
    old = settings(conn, box)
    new = {"base": old["base"] if base is None else clean_base(base), "proxy": old["proxy"] if proxy is None else clean_proxy(proxy)}
    for name, value in new.items():
        if value:
            conn.execute("INSERT INTO secret (kind, owner_id, name, ciphertext, updated) VALUES (?,0,?,?,?) ON CONFLICT(kind, owner_id, name) "
                         "DO UPDATE SET ciphertext = excluded.ciphertext, updated = excluded.updated", (KIND, name, box.encrypt(value), now))
        else:
            conn.execute("DELETE FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (KIND, name))
    store.write_audit(conn, now, author, "tg_route", {"relay": bool(new["base"]), "proxy": bool(new["proxy"]),
                                                       "changed": sorted(k for k in new if new[k] != old[k])})
    global _cache
    _cache = (0.0, {})
    return new


def refresh() -> None:
    """Forget what this process read: the next call reads the base (another worker of the panel may have saved new settings)."""
    global _cache
    _cache = (0.0, {})


def current() -> dict:
    """The settings of this process (read from the base at most once a minute); none bound or unreadable: direct."""
    global _cache
    at, found = _cache
    if found and time.monotonic() - at < TTL:
        return found
    found = {"base": "", "proxy": ""}
    if _BOUND is not None:
        try:
            conn = store.open_db(_BOUND[0])
            try:
                found = settings(conn, _BOUND[1]())
            finally:
                conn.close()
        except Exception:                                        # noqa: BLE001 — no table yet, a busy base: direct this time
            found = {"base": "", "proxy": ""}
    _cache = (time.monotonic(), found)
    return found


def url(path: str, route: Optional[dict] = None) -> str:
    """The address of a call: `path` is «bot<token>/<method>» or «file/bot<token>/<path>»."""
    route = current() if route is None else route
    return (route.get("base") or DEFAULT).rstrip("/") + "/" + path.lstrip("/")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _proxied(proxy: str):
    """A transport through the proxy (web only, no redirects), as transport.urllib_transport."""
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler({"https": proxy, "http": proxy}), urllib.request.UnknownHandler(),
                    urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(), urllib.request.HTTPDefaultErrorHandler(), _NoRedirect(),
                    urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)

    def send(method, address, headers, body, timeout: float = 30):
        request = urllib.request.Request(address, data=body, method=method, headers=headers)
        try:
            with opener.open(request, timeout=timeout) as response:
                data = response.read(MAX_BODY + 1)
                if len(data) > MAX_BODY:
                    raise OSError("ответ сервера слишком большой")
                return response.status, {k.lower(): v for k, v in response.headers.items()}, data
        except urllib.error.HTTPError as err:
            try:
                return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read(MAX_BODY)
            except http.client.HTTPException:
                raise OSError("обрыв ответа") from None
        except http.client.HTTPException:
            raise OSError("обрыв ответа") from None
    return send


def call(http_, method: str, path: str, headers: dict, body: Optional[bytes]):
    """One request to the Bot API along the route: the relay instead of api.telegram.org, the proxy when the transport is the real one
    (a test's fake transport is kept, only the address changes)."""
    from .transport import urllib_transport
    route = current()
    target = url(path, route)
    headers = dict(headers or {})
    if not any(k.lower() == "user-agent" for k in headers):
        headers["User-Agent"] = USER_AGENT
    if route.get("proxy") and http_ is urllib_transport:
        return _proxied(route["proxy"])(method, target, headers, body)
    return http_(method, target, headers, body)
