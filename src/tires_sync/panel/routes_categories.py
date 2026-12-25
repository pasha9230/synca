"""«Настройки → Каналы продаж → Категории товаров» (the owner 2026-12-17, макет 3; categories.py): two tables of switches —
«Что берём у поставщиков» (category × supplier) and «Куда продаём» (category × channel). One «Проверить и сохранить»: «было → станет» per
channel (the positions of a category that pass the channel's settings), a tick when something goes off, the journal. Changes the
administrator (the rights of «Каналы продаж»: «Настройка» to change); the partner sees."""
from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from flask import current_app, flash, redirect, render_template, request

from .. import categories, channels, connections
from ..filters import exclusion_reason
from ..settings_store import active_settings
from ..suppliers import supplier_of_id
from .common import author, can_post, changed_after_check, get_conn, login_required, now_iso


def _offers(conn, settings):
    from .data import load_merged
    try:
        return list((load_merged(conn, settings, current_app.config["UNLOAD_PATH"]).offers or {}).values())
    except Exception:                       # no unload yet: the page still opens, the counts are «—»
        return None


def _wheel_count(conn, settings):
    """The discs in WebMIM's disc unload now (None: no unload)."""
    from ..fetcher import wheel_snapshot_path
    from ..webmim_wheels import parse_unload
    try:
        path = wheel_snapshot_path(Path(current_app.config["UNLOAD_PATH"]))
        return len(parse_unload(path.read_bytes(), connections.supplier_territory(conn, 1, settings)).offers)
    except (OSError, ET.ParseError, ValueError, KeyError):
        return None


def _wheel_ads(conn, account_id=connections.PRIMARY_ACCOUNT):
    """The disc ads in an Avito account's feed now (None: no feed)."""
    account = connections.get_account(conn, account_id)
    root = current_app.config.get("FEED_ROOT")
    if not account or not root:
        return None
    try:
        feed = ET.fromstring((Path(root) / account["feed_token"] / "avito_feed.xml").read_bytes())
    except (OSError, ET.ParseError):
        return None
    return sum(1 for a in feed.findall("Ad") if (a.findtext("Id") or "").startswith("wheel_"))


def _columns(conn):
    """The channels of «Каналы продаж» as columns: {channel, key, name, kind, follows} (`follows`: the bot built as the site)."""
    out = []
    for a in connections.list_feed_accounts(conn):
        out.append({"channel": channels.avito(a["id"]), "kind": "Авито"})
    out += [{"channel": channels.SITE, "kind": "Сайт"}, {"channel": channels.B2B, "kind": "B2B"}]
    for row in channels.list_extra(conn):
        out.append({"channel": channels.extra_key(row["id"]), "kind": channels.KIND_NAMES.get(row["kind"], row["kind"]), "bot": row["kind"] == channels.BOT,
                    "off": not row["enabled"]})
    from .. import bot
    bot_site = bot.mode(conn) != "own"
    for c in out:
        c["name"] = channels.name_of(conn, c["channel"])
        c["key"] = c["channel"].replace(":", "-")
        c["follows"] = "Сайт" if c.get("bot") and bot_site else ""
    return out


def _cell(off, col, category):
    """The channel's switch of a category on this page (None: «—»): the bot carries no discs (it has no file)."""
    if col.get("bot") and category == "wheels":
        return None
    return categories.channel_cell(off, col["channel"], category)


def _channel_settings(conn, channel, settings, offers, off):
    """The settings a channel is built with, with its blocks `off` (None for the client's panel: it filters by channels.B2BTerms)."""
    account = channels.account_of(channel)
    if account is not None:
        base = connections.effective_settings(conn, account, settings, account_brands=False)
        return channels.narrowed(base, off)
    if channel == channels.SITE:
        return channels.site_settings(conn, settings, offers, off=off)
    if channel == channels.B2B:
        return None
    return channels.extra_settings(conn, channel, settings, off=off)


def _counts(conn, channel, settings, offers, off):
    """{tyre category: positions that pass the channel's settings}."""
    got = Counter()
    if offers is None:
        return got
    if channel == channels.B2B:
        terms = channels.b2b_terms(conn, off=off)
        for o in offers:
            if o.stock > 0 and not terms.tires_off and not terms.hides(o):
                got[categories.of_offer(o)] += 1
        return got
    eff = _channel_settings(conn, channel, settings, offers, off)
    for o in offers:
        if exclusion_reason(o, eff) is None:
            got[categories.of_offer(o)] += 1
    return got


def _with_suppliers(off, tokens):
    new = {b: set(v) for b, v in off.items()}
    new[categories.SUPCAT] = set(tokens)
    return new


def register(app) -> None:

    def _state(conn):
        suppliers = connections.list_suppliers(conn)
        rows = categories._rows(conn)
        sup = {(c, s["id"]): categories.supplier_on(conn, c, s["id"], rows) for c in categories.CATEGORIES for s in suppliers
               if categories.sends(c, s["id"])}
        cols = _columns(conn)
        offs = {c["channel"]: (channels.site_offs(conn, _offers(conn, active_settings(conn))) if c["channel"] == channels.SITE
                               else channels.offs(conn, c["channel"])) for c in cols}
        return suppliers, rows, sup, cols, offs

    def _form(suppliers, sup, cols, offs):
        """(wanted supplier switches, {channel: new blocks}) as the form left them; a cell not on the form keeps its value."""
        listed = set(request.form.getlist("cell"))
        ticked = set(request.form.getlist("on"))
        new_sup = dict(sup)
        for (c, sid) in sup:
            key = "s|%s|%d" % (c, sid)
            if key in listed:
                new_sup[(c, sid)] = key in ticked
        new_offs = {}
        for col in cols:
            if col["follows"]:
                continue
            wanted = {}
            for c in categories.CATEGORIES:
                key = "c|%s|%s" % (c, col["key"])
                if key in listed and _cell(offs[col["channel"]], col, c) is not None:
                    wanted[c] = key in ticked
            new = categories.applied(offs[col["channel"]], col["channel"], wanted)
            if any(set(new.get(b, ())) != set(offs[col["channel"]].get(b, ())) for b in ("sections", categories.CAT_ON)):
                new_offs[col["channel"]] = new
        return new_sup, new_offs

    def _preview(conn, settings, sup, new_sup, cols, offs, new_offs):
        """[{name, category, was, will, words}] of every channel and category that changes; `gone`: positions taken off in all."""
        offers = _offers(conn, settings)
        tokens_new = {"%s|%d" % (c, sid) for (c, sid), on in new_sup.items() if c in categories.TYRES and not on}
        sup_changed = tokens_new != categories.supplier_tokens(conn)
        wheels_sup_was, wheels_sup_will = sup.get(("wheels", 1), False), new_sup.get(("wheels", 1), False)
        lines, gone, uncounted = [], 0, False
        for col in cols:
            if col["follows"]:
                continue
            channel = col["channel"]
            old = offs[channel]
            new = _with_suppliers(new_offs.get(channel, old), tokens_new)
            if channel in new_offs or sup_changed:
                was, will = _counts(conn, channel, settings, offers, old), _counts(conn, channel, settings, offers, new)
                for c in categories.TYRES:
                    if offers is None:
                        if categories.channel_cell(old, channel, c) != categories.channel_cell(new, channel, c):
                            lines.append({"name": col["name"], "category": categories.name(c), "was": "?", "will": "?"})
                            uncounted = True
                        continue
                    if was[c] != will[c]:
                        lines.append({"name": col["name"], "category": categories.name(c), "was": was[c], "will": will[c]})
                        gone += max(0, was[c] - will[c])
            cell_was = _cell(old, col, "wheels")
            if cell_was is None:
                continue
            on_was = bool(cell_was) and wheels_sup_was
            on_will = bool(_cell(new, col, "wheels")) and wheels_sup_will
            if on_was == on_will:
                continue
            from .. import wheel_channel
            path = current_app.config["UNLOAD_PATH"]
            account = channels.account_of(channel)
            if on_was:
                was = _wheel_ads(conn, account) if account is not None else wheel_channel.count(conn, channel, old, path, settings)
                lines.append({"name": col["name"], "category": "Диски", "was": "?" if was is None else was, "will": 0,
                              "words": "вкладка «Диски» у клиентов скроется (заказы остаются)" if channel == channels.B2B
                              else "диски снимутся с канала"})
                gone += was or 0
                uncounted = uncounted or was is None
            else:
                try:                                   # «Диски» just taken at WebMIM in the same save: not counted yet («?»)
                    will = wheel_channel.count(conn, channel, new, path, settings) if wheels_sup_was else None
                except Exception:                      # noqa: BLE001 - not counted: said so
                    will = None
                words = ("вкладка «Диски» у клиентов: цена дисков Авито со скидкой уровня" if channel == channels.B2B else
                         "по «Общие настройки → Диски»: наценки, адреса и «Публиковать»" if account is not None else
                         "по наценкам «Общие настройки → Диски»; бренды и диаметры — на странице канала")
                lines.append({"name": col["name"], "category": "Диски", "was": 0, "will": "?" if will is None else will, "words": words})
        return {"lines": lines, "gone": gone, "big": gone > 0 or uncounted, "uncounted": uncounted, "counted": offers is not None}

    def _render(conn, settings, *, sup=None, new_offs=None, preview=None, seen="", error="", changed_after=False):
        suppliers, rows, saved_sup, cols, offs = _state(conn)
        sup = saved_sup if sup is None else sup
        view_offs = dict(offs, **(new_offs or {}))
        offers = _offers(conn, settings)
        per = Counter()
        if offers is not None:
            for o in offers:
                per[(categories.of_offer(o), supplier_of_id(o.goods_id))] += 1
        wheels = _wheel_count(conn, settings)
        cats = []
        for c, meta in categories.CATEGORIES.items():
            cells = []
            for s in suppliers:
                if not categories.sends(c, s["id"]):
                    cells.append(None)
                    continue
                count = (wheels if c == "wheels" else (per.get((c, s["id"]), 0) if offers is not None else None))
                cells.append({"key": "s|%s|%d" % (c, s["id"]), "on": sup[(c, s["id"])], "count": count,
                              "new": categories.is_new(conn, c, s["id"], rows), "supplier_off": not s["on"]})
            anywhere = any(cell and cell["on"] for cell in cells)
            ch_cells = []
            for col in cols:
                if col["follows"]:
                    ch_cells.append({"follows": col["follows"]})
                    continue
                cell = _cell(view_offs[col["channel"]], col, c)
                ch_cells.append(None if cell is None else {"key": "c|%s|%s" % (c, col["key"]), "on": cell})
            total = sum(cell["count"] or 0 for cell in cells if cell and cell["on"] and cell["count"] is not None)
            cats.append({"key": c, "name": meta["name"], "hint": meta["hint"], "cells": cells, "anywhere": anywhere, "channels": ch_cells,
                         "total": total})
        return render_template("settings_categories.html", tab="channels", chtab="categories", suppliers=suppliers, cats=cats, cols=cols,
                               preview=preview, seen=seen, error=error, changed_after=changed_after,
                               can_save=can_post("settings_categories_save"))

    @app.route("/settings/categories")
    @login_required
    def settings_categories_page():
        conn = get_conn()
        return _render(conn, active_settings(conn))

    @app.route("/settings/categories", methods=["POST"])
    @login_required
    def settings_categories_save():
        conn = get_conn()
        settings = active_settings(conn)
        suppliers, _rows, sup, cols, offs = _state(conn)
        new_sup, new_offs = _form(suppliers, sup, cols, offs)
        if new_sup == sup and not new_offs:
            flash("Изменений нет.")
            return redirect("/settings/categories")
        seen = hashlib.sha256(json.dumps([sorted((list(k), v) for k, v in new_sup.items()),
                                          sorted((ch, {b: sorted(v) for b, v in o.items() if b in ("sections", categories.CAT_ON)})
                                                 for ch, o in new_offs.items())], sort_keys=True, default=str).encode()).hexdigest()[:16]
        preview = _preview(conn, settings, sup, new_sup, cols, offs, new_offs)
        if request.form.get("do") != "save" or request.form.get("seen") != seen:
            return _render(conn, settings, sup=new_sup, new_offs=new_offs, preview=preview, seen=seen,
                           changed_after=changed_after_check(request.form, seen))
        if preview["big"] and request.form.get("ack") != "1":
            return _render(conn, settings, sup=new_sup, new_offs=new_offs, preview=preview, seen=seen,
                           error="Отметьте «Понимаю, позиции снимутся» — изменение снимает позиции с каналов.")
        names = {("supplier", s["id"]): s["name"] for s in suppliers}
        names.update({("channel", c["channel"]): c["name"] for c in cols})
        said = categories.save(conn, new_sup, {ch: (offs[ch], new) for ch, new in new_offs.items()}, now_iso(), author(), names)
        flash("Сохранено: %s. Применится в ближайший цикл." % ("; ".join(said) or "без изменений"))
        return redirect("/settings/categories")
