"""The photo of a position under the link of one account: `/img/<feed token>/<code>.jpg`.

Every account of ours gives Avito its own photo links, so the same position does not carry one and the same address in two accounts. The picture
itself is the supplier's: it is copied once (https only, public hosts only, small, really an image) and served from our disk. No login: the feed
token of the account is the key, as it is for the feed itself."""
from __future__ import annotations

import hmac
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from datetime import timedelta
from pathlib import Path

from flask import abort, send_file

from .. import connections, photo_cache, share_photos, store, wheel_images
from ..settings_store import active_settings
from ..suppliers import supplier_of_id
from ..fetcher import wheel_snapshot_path
from ..webmim_wheels import parse_unload as parse_wheels
from .common import get_conn, now
from .data import load_merged, stale_unload

NAME = re.compile(r"^([0-9A-Za-z.\-]{1,60})\.jpg$")
TOKEN = re.compile(r"^[0-9a-f]{32}$")
KINDS = photo_cache.KINDS
FAILED_FOR = timedelta(minutes=15)           # an address without a photo (404, not an image, too big) is not asked again this long
FAILED_SOON = timedelta(minutes=2)           # a passing trouble: a timeout, DNS, 5xx, a cut (the memory of one process, both)
FAILED_MAX = 5000


def _wheels_here(conn, account_id: int) -> bool:
    """Disc photos are served for an account that carries discs: the main one as before, another one while «Диски» is on there (switched
    off, its disc ads leave the feed in the same cycle)."""
    from .. import categories
    return account_id == connections.PRIMARY_ACCOUNT or categories.wheels_on(conn, account_id)


def _failed_lately(app, url: str) -> bool:
    until = app.extensions.get("img_failed", {}).get(url)
    return until is not None and now() < until


def _note_failed(app, url: str, final: bool) -> None:
    """By the address of the picture, not by the position: a new address of the supplier is tried at once."""
    failed = app.extensions.setdefault("img_failed", {})
    if len(failed) >= FAILED_MAX:                                   # the old ones never pile up
        for old in [u for u, t in list(failed.items()) if t <= now()] or list(failed)[:FAILED_MAX // 2]:
            failed.pop(old, None)
    failed[url] = now() + (FAILED_FOR if final else FAILED_SOON)


def cache_dir(app) -> Path:
    return photo_cache.root(app.config["DB_PATH"], app.config.get("IMG_ROOT"))


def _processed(folder: Path, code: str, style: dict):
    """The path of the picture of `code` with the account's look (made from the stored original once), or None when it cannot be made."""
    from .. import photo_style
    target = folder / "styled" / ("%s.%s.jpg" % (code, photo_style.version(style)))
    if target.is_file():
        return target
    for kind in KINDS:
        original = folder / ("%s.%s" % (code, kind))
        if original.is_file():
            data = photo_style.process(original.read_bytes(), style)
            if data is None:
                return None
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=code + ".", suffix=".part")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                os.chmod(tmp, 0o644)
                os.replace(tmp, str(target))
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            return target
    return None


_WHEELS = None                                                  # (path, inode, mtime_ns, size, territory, parsed): one parsed wheel file per process


def _wheel_offers(path: Path, territory):
    """The parsed wheel unload, kept while the file is the same (path, mtime, size) and the territory too: an unknown code under the wheel
    feed's token must not parse the whole XML again on every request. Raises OSError / ET.ParseError as parsing does."""
    global _WHEELS
    st = path.stat()
    key = (str(path), st.st_ino, st.st_mtime_ns, st.st_size, territory)
    cached = _WHEELS
    if cached is not None and cached[:5] == key:
        return cached[5]
    parsed = parse_wheels(path.read_bytes(), territory)
    _WHEELS = key + (parsed,)
    return parsed


def _held_offer(conn, settings, base, parsed, account_id: int, code: str):
    """The position of an ad held on an old secondary WebMIM unload (the cycle keeps it as it was, its photo link stays) from the raw parse
    of that file, as before run tails4, so that Avito does not lose its photo while it is not in our cache. Only a code that the panel's
    set lacks because its supplier is held, that is in the file and that this account has published (a set of four by its single code)."""
    sid = supplier_of_id(code)
    if code in parsed.offers or sid not in parsed.unavailable:
        return None
    if not any(re.sub(r"-x\d+$", "", gid) == code for gid in store.load_published(conn, account_id)):
        return None
    held = stale_unload(conn, settings, base, sid)
    return held[0].offers.get(code) if held is not None else None


def register(app) -> None:
    @app.route("/img/<token>/<name>")
    def account_photo(token, name):
        found = NAME.match(name)
        if not TOKEN.match(token) or not found:
            abort(404)
        conn = get_conn()
        account = next((a for a in connections.list_accounts(conn) if hmac.compare_digest(str(a["feed_token"] or ""), token)), None)
        if account is None:
            abort(404)
        code = found.group(1)
        wheel_code = code.startswith("w-")
        if wheel_code and (not re.fullmatch(r"w-[0-9]{1,40}", code) or not _wheels_here(conn, account["id"])):
            abort(404)
        folder = cache_dir(app)
        style = connections.get_photo_style(conn, account["id"])
        if style:                                                   # the account has its own look: its processed copy is served (made once per style)
            processed = _processed(folder, code, style)
            if processed is not None:
                return send_file(str(processed), mimetype="image/jpeg", max_age=86400)
        for kind, mimetype in KINDS.items():
            path = folder / ("%s.%s" % (code, kind))
            if path.is_file():
                return send_file(str(path), mimetype=mimetype, max_age=86400)
        settings = active_settings(conn)
        if wheel_code:
            territory = connections.supplier_territory(conn, 1, settings)
            try:
                offer = _wheel_offers(wheel_snapshot_path(Path(app.config["UNLOAD_PATH"])), territory).offers.get(code[2:])
            except (OSError, ET.ParseError):
                offer = None
            urls = ([offer.image] if offer and offer.image else []) + wheel_images.sources(conn, code[2:])
            urls = list(dict.fromkeys(urls))
        else:
            parsed = load_merged(conn, settings, app.config["UNLOAD_PATH"])
            offer = parsed.offers.get(code) or _held_offer(conn, settings, app.config["UNLOAD_PATH"], parsed, account["id"], code)
            urls = [offer.image] if offer and offer.image else []
        fetch = app.config.get("PHOTO_FETCH") or share_photos.fetch
        data, kind = None, None
        for url in urls:
            if _failed_lately(app, url):
                continue
            try:
                data, kind = fetch(url)
            except share_photos.PhotoError as err:
                _note_failed(app, url, err.final)
                continue
            if kind not in KINDS:
                _note_failed(app, url, True)
            break
        if data is None:
            abort(404)
        if kind not in KINDS:
            abort(404)
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(folder), prefix=code + ".", suffix=".part")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.chmod(tmp, 0o644)
            os.replace(tmp, str(folder / ("%s.%s" % (code, kind))))
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        if style:
            processed = _processed(folder, code, style)
            if processed is not None:
                return send_file(str(processed), mimetype="image/jpeg", max_age=86400)
        return send_file(str(folder / ("%s.%s" % (code, kind))), mimetype=KINDS[kind], max_age=86400)
