"""The webhooks of the panel to the site (API v1, stage 2, the owner 2026-12-07): order.updated / order.cancelled (the whole TsOrder with its
version) and catalog.changed (a ping) go to «Адрес вебхука сайта» of «Подключения → Сайт» (empty — nothing is queued). Each is signed:
X-TS-Signature: t=<unix>,v1=<hex HMAC-SHA256(secret, t + "." + body)>, X-TS-Event-Id = the event's UUID; the secret is its own, issued on
the same page (shown once, kept encrypted). The sending is the minutely timer's (chats-sync, flush), never a request of the panel or of the
site. A failure is tried again after 1 m, 5 m, 30 m, 2 h, 6 h, 24 h; then the event is «не дошло» (the journal) and the administrator gets a
task (one open at a time)."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Callable, Optional
from urllib.parse import urlsplit

from . import store

URL_KEY = "site_webhook_url"
SECRET_KIND, SECRET_NAME = "site", "webhook_secret"
TASK_KEY = "site_webhook_task"               # the open task «не дошло» (one at a time)
RETRY_MINUTES = (1, 5, 30, 120, 360, 1440)
BATCH = 5                                    # events a minute at most (HANDOFF §7: a hung site never holds the timer)
TIMEOUT = 10
URL_MAX = 500
KEEP_DAYS = 14                               # the sent events are kept this long
PENDING_MAX = 1000                           # a site that never answers never fills the base: past this nothing more is queued
_INNER = (".localhost", ".local", ".internal", ".lan", ".home", ".corp")


def url(conn) -> str:
    return store.get_state(conn, URL_KEY) or ""


def clean_url(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > URL_MAX or not text.startswith("https://") or any(c.isspace() for c in text) or len(text) <= len("https://"):
        raise ValueError("Адрес вебхука сайта: https://… без пробелов, до %d знаков." % URL_MAX)
    if not _outside(text):
        raise ValueError("Адрес вебхука сайта: только внешний адрес сайта (не localhost, не внутренний IP, без логина в адресе).")
    return text


def _outside(text: str) -> bool:
    """An address of the internet: no login in it, no localhost, no inner name, no IP of the server's own networks (the panel never posts
    inside its own network by a stored address)."""
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").rstrip(".").lower()
        parts.port                                          # a bad port raises
    except ValueError:
        return False
    if not host or parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    if host == "localhost" or host.endswith(_INNER) or "." not in host and ":" not in host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True
    return ip.is_global


class InnerAddress(OSError):
    """The name of the site's address leads inside our network at the moment of the send."""


class NameNotFound(OSError):
    """The name of the site's address is not found now (DNS): a network trouble, tried again later."""


ANSWER_MAX = 64 * 1024                       # the site's answer is never read: only its status counts
DNS_SECONDS = 5


def _public_addresses(host: str, port: int) -> list:
    """Every address of the name, each of the internet (one inner — none is used)."""
    import concurrent.futures
    import socket
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        found = pool.submit(socket.getaddrinfo, host, port, proto=socket.IPPROTO_TCP).result(timeout=DNS_SECONDS)
    except (OSError, UnicodeError, concurrent.futures.TimeoutError):
        raise NameNotFound("адрес вебхука не найден") from None
    finally:
        pool.shutdown(wait=False)
    addresses = list(dict.fromkeys(info[4][0] for info in found))
    if not addresses:
        raise NameNotFound("адрес вебхука не найден")
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses):
        raise InnerAddress("адрес вебхука ведёт во внутреннюю сеть")
    return addresses


def pinned_transport(method: str, target: str, headers: dict, body: Optional[bytes], timeout: float = TIMEOUT):
    """(status, headers, body) of the site's answer, sent to an address the name has NOW, every one checked public and then pinned (audit
    2026-12-23): a name that leads to 127.0.0.1 / 169.254.169.254, or changes to one between the check and the connection (DNS rebinding),
    is never posted to; the addresses are tried in turn (IPv6 first without a route: the IPv4 one); the certificate is still checked for the
    name; a redirect is never followed (its status is the answer)."""
    import http.client
    from .share_photos import _PinnedHTTPS
    parts = urlsplit(target)
    if parts.scheme != "https" or not parts.hostname or not _outside(target):
        raise InnerAddress("адрес вебхука не внешний https")
    port = parts.port or 443
    path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    sent = dict({"User-Agent": "tires-sync/1"}, **headers)
    failure: Optional[OSError] = None
    for ip in _public_addresses(parts.hostname, port):
        connection = _PinnedHTTPS(parts.hostname, port, ip, timeout)
        try:
            connection.connect()
        except OSError as err:                          # no route to this address: the next one
            failure = err
            connection.close()
            continue
        try:
            connection.request(method, path, body=body, headers=sent)
            response = connection.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read(ANSWER_MAX)
        except http.client.HTTPException as cut:
            raise OSError("обрыв ответа сайта (%s)" % type(cut).__name__) from None
        finally:
            connection.close()
    raise failure or OSError("адрес вебхука не отвечает")


def has_secret(conn) -> bool:
    return conn.execute("SELECT 1 FROM secret WHERE kind = ? AND owner_id = 0 AND name = ?", (SECRET_KIND, SECRET_NAME)).fetchone() is not None


def issue_secret(conn, box, now: str, author: str) -> str:
    """A new secret of the webhooks (shown once by the caller): the site must take it at once, the old one stops signing."""
    from . import connections
    token = secrets.token_urlsafe(32)
    connections.set_secret(conn, box, SECRET_KIND, 0, SECRET_NAME, token, now, author)
    store.write_audit(conn, now, author, "site_webhook_secret", {})
    return token


def sign(secret: str, body: bytes, t: int) -> str:
    digest = hmac.new(secret.encode("utf-8"), str(t).encode("ascii") + b"." + body, hashlib.sha256).hexdigest()
    return "t=%d,v1=%s" % (t, digest)


def enqueue(conn, kind: str, data: dict, now: str) -> Optional[str]:
    """Queue an event (no address or secret of the site, or PENDING_MAX waiting — nothing). Returns its id."""
    if not url(conn) or not has_secret(conn) or pending(conn) >= PENDING_MAX:
        return None                               # no secret — nothing could be signed; too many — the site reconciles by /changes
    event_id = str(uuid.uuid4())
    body = json.dumps({"id": event_id, "type": kind, "occurredAt": now[:19] + "+03:00", "data": data}, ensure_ascii=False, separators=(",", ":"))
    conn.execute("INSERT INTO site_outbox (event_id, type, body, created_at, next_at) VALUES (?,?,?,?,?)", (event_id, kind, body, now, now[:19]))
    conn.commit()
    return event_id


def pending(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM site_outbox WHERE status = 'pending'").fetchone()[0]


def _later(now: str, minutes: int) -> str:
    return (datetime.fromisoformat(now[:19]) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def flush(conn, box, http: Callable, now: str, clock: Callable[[], float], limit: int = BATCH) -> dict:
    """Send the events that are due (oldest first, `limit` at most). A network failure stops the run (the next ones would fail the same).
    {"sent", "failed", "retry"}."""
    done = {"sent": 0, "failed": 0, "retry": 0}
    target = url(conn)
    if not target or box is None or not _outside(target):
        return done
    from . import connections
    secret = connections.get_secret(conn, box, SECRET_KIND, 0, SECRET_NAME)
    if not secret:
        return done
    rows = conn.execute("SELECT id, event_id, type, body, attempts FROM site_outbox WHERE status = 'pending' AND next_at <= ? ORDER BY id LIMIT ?",
                        (now[:19], limit)).fetchall()
    for row_id, event_id, kind, body, attempts in rows:
        raw = body.encode("utf-8")
        headers = {"Content-Type": "application/json", "X-TS-Signature": sign(secret, raw, int(clock())), "X-TS-Event-Id": event_id}
        error = ""
        try:
            status, _h, _b = http("POST", target, headers, raw)
            if 200 <= int(status) < 300:
                conn.execute("UPDATE site_outbox SET status = 'sent', attempts = ?, done_at = ?, last_error = '' WHERE id = ?",
                             (attempts + 1, now, row_id))
                conn.commit()
                done["sent"] += 1
                continue
            error = "HTTP %s" % status
        except Exception as err:                       # noqa: BLE001 — a network failure: tried again later
            error = type(err).__name__
        tries = attempts + 1
        if tries > len(RETRY_MINUTES):
            conn.execute("UPDATE site_outbox SET status = 'failed', attempts = ?, last_error = ?, done_at = ? WHERE id = ?", (tries, error, now, row_id))
            conn.commit()
            store.write_audit(conn, now, "site", "site_hook_failed", {"event": event_id, "type": kind, "error": error})
            _task(conn, kind, error, now)
            done["failed"] += 1
        else:
            conn.execute("UPDATE site_outbox SET attempts = ?, last_error = ?, next_at = ? WHERE id = ?",
                         (tries, error, _later(now, RETRY_MINUTES[tries - 1]), row_id))
            conn.commit()
            done["retry"] += 1
        if not error.startswith("HTTP"):
            break
    border = _later(now, -KEEP_DAYS * 24 * 60)
    conn.execute("DELETE FROM site_outbox WHERE status = 'sent' AND done_at < ?", (border,))
    conn.commit()
    return done


def _task(conn, kind: str, error: str, now: str) -> None:
    """A task to the administrator, unless one is open already."""
    from . import order_notify, tasks
    held = store.get_state(conn, TASK_KEY)
    if held and held.isdigit() and conn.execute("SELECT 1 FROM callback_task WHERE id = ? AND done_at IS NULL AND cancelled_at IS NULL",
                                                (int(held),)).fetchone():
        return
    admin = order_notify.get_owner_login(conn)
    try:
        task_id = tasks.add(conn, kind="other", title="Сайт не получил событие «%s»" % kind, due_at=now[:16],
                            note="Вебхук не дошёл за сутки повторов (%s). Проверьте адрес вебхука и секрет в «Подключения → Сайт»; "
                                 "сайт сверится сам по /orders/changes и /catalog." % error, now=now, author="site", assignee=admin or None,
                            owner_login=admin or "owner")
    except Exception:                                  # noqa: BLE001 — the journal has the failure anyway
        conn.rollback()
        return
    store.set_state(conn, TASK_KEY, str(task_id))
