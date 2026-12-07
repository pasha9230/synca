"""«Настройки → Каналы продаж» (the owner 2026-12-07, plans/2026-12-07-channel-terms-plan.md; channels.py): per Avito account of the feed and
the site — «Что выгружать» (blocks «Как общие» / «Своё»), «Цены и наценки» (corrections in points over the general «Бренды и наценки»,
«Действует с», planned rows cancelled), «История». Every save goes through «было → станет» (the cycle's own decisions for an account, the
build of the catalog for the site); a big cut needs its own tick. The rights: «Настройка», as «Бренды и наценки» (owner, partner)."""
from __future__ import annotations

import dataclasses
import hashlib
import json
from collections import Counter
from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request

from .. import account_brands, channels, connections, store
from ..settings_store import active_settings
from .common import author, get_conn, login_required, now, now_iso


def _ru_day(day: str) -> str:
    try:
        return date.fromisoformat(day).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return day or "с самого начала"


def register(app) -> None:
    app.jinja_env.filters["ru_day"] = _ru_day

    def _key_of(channel: str) -> str:
        return "site" if channel == channels.SITE else "avito-%d" % channels.account_of(channel)

    def _channel(key: str) -> str:
        if key == "site":
            return channels.SITE
        if key.startswith("avito-") and key[6:].isdigit():
            account = connections.get_account(get_conn(), int(key[6:]))
            if account is not None:
                return channels.avito(account["id"])
        abort(404)

    def _name(conn, channel: str) -> str:
        return "Сайт" if channel == channels.SITE else connections.display_name(conn, channels.account_of(channel))

    def _loads(conn, settings):
        """(parsed, ref) as the cycle reads them; (None, None) when they cannot be read (no unload yet): the page still opens."""
        from .data import load_merged, load_reference
        try:
            return load_merged(conn, settings, app.config["UNLOAD_PATH"]), load_reference(app.config["REFERENCE_PATH"])
        except Exception:
            return None, None

    def _offers(parsed):
        return list((getattr(parsed, "offers", None) or {}).values())

    # --- «Что выгружать» ---------------------------------------------------------------------------------------------------------

    def _universe(conn, settings, parsed, off):
        """{block: [{value, label, count}]}: what a block may switch off — the brands the general «Бренды» publish, the seasons, the
        studs, the radii of the loads from the general minimum, the types of car (never «LT»), the suppliers; a value switched off
        that is no longer there is shown too."""
        offers = _offers(parsed)
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        count = {b: Counter() for b in channels.BLOCKS}
        from ..suppliers import supplier_of_id
        for o in offers:
            count["brands"][o.brand_key] += 1
            count["seasons"][o.season.value] += 1
            if o.season.value == "winter":
                count["studs"]["studded" if o.studded else "plain"] += 1
            count["radii"][str(int(o.diameter))] += 1
            count["cars"][(o.car_type or "").strip().upper()] += 1
            count["suppliers"][str(supplier_of_id(o.goods_id))] += 1
        radii = {r for r in count["radii"] if int(r) >= settings.min_diameter} or {str(r) for r in range(max(settings.min_diameter, 13), 23)}
        values = {
            "brands": [(k, account_brands.label(k, suppliers)) for k in sorted(account_brands.general_brands(settings) | off["brands"],
                                                                                key=lambda k: account_brands.label(k, suppliers))],
            "seasons": list(channels.SEASONS.items()), "studs": list(channels.STUDS.items()),
            "radii": [(r, "R%s" % r) for r in sorted(radii | off["radii"], key=int)],
            "cars": list(channels.CARS.items()),
            "suppliers": [(str(i), n) for i, n in suppliers.items()]}
        return {b: [{"value": v, "label": l, "count": count[b].get(v, 0)} for v, l in values[b]] for b in channels.BLOCKS}

    def _form_offs(universe, old):
        new = {}
        for block in channels.BLOCKS:
            if request.form.get("m_" + block) != "own":
                new[block] = set()
                continue
            listed = {u["value"] for u in universe[block]}
            ticked = set(request.form.getlist("v_" + block))
            new[block] = (old[block] - listed) | {v for v in listed if v not in ticked}
        return new

    # --- «Цены и наценки» ------------------------------------------------------------------------------------------------------------

    def _general_pct(settings):
        """{(BRAND, season): (small, large)}: the general percent of a brand (the first supplier's when several carry it)."""
        out = {}
        for key, rule in sorted(settings.pricing.items(), key=lambda kv: (":" in kv[0][0], kv[0][0])):
            season = getattr(key[1], "value", str(key[1]))
            out.setdefault((channels.clean_brand(key[0]), season), (rule.pct_small, rule.pct_large))
        return out

    def _price_rows(settings, marks):
        general = _general_pct(settings)
        rows = []
        for brand in sorted({b for b, _ in general}):
            cells = []
            for season in channels.SEASONS:
                for size in channels.SIZES:
                    pct = general.get((brand, season))
                    if pct is None:
                        cells.append(None)
                        continue
                    base = pct[0] if size == "small" else pct[1]
                    own = marks.get((brand, season, size), 0.0)
                    total = channels.delta_of(marks, brand, season, size)
                    cells.append({"season": season, "size": size, "own": own, "base": base, "total": total, "result": round(base + total, 2)})
            rows.append({"brand": brand, "whole": marks.get((brand, "*", "*"), 0.0), "cells": cells,
                         "differs": bool(marks.get((brand, "*", "*"))) or any(c and c["own"] for c in cells)})
        return rows

    def _num(raw: str, what: str) -> float:
        raw = (raw or "").strip().replace(",", ".").replace("−", "-").replace(" ", "")
        if not raw:
            return 0.0
        try:
            return channels.check_value(float(raw))
        except ValueError:
            raise ValueError("%s: поправка — число от −10 до +10 п. п." % what)

    def _form_marks(settings):
        wanted = {channels.ALL: _num(request.form.get("all", ""), "Ко всем брендам")}
        general = _general_pct(settings)
        for brand in sorted({b for b, _ in general}):
            wanted[(brand, "*", "*")] = _num(request.form.get("b|" + brand, ""), brand)
            for season in channels.SEASONS:
                if (brand, season) not in general:
                    continue
                for size in channels.SIZES:
                    wanted[(brand, season, size)] = _num(request.form.get("c|%s|%s|%s" % (brand, season, size), ""),
                                                         channels.key_label(brand, season, size))
        return wanted

    def _valid_from(today: str) -> str:
        raw = (request.form.get("valid_from") or "").strip()
        if not raw:
            return ""
        try:
            day = date.fromisoformat(raw).isoformat()
        except ValueError:
            raise ValueError("«Действует с»: дата в виде ДД.ММ.ГГГГ.")
        return day if day > today else ""

    # --- «было → станет» -----------------------------------------------------------------------------------------------------------

    def _price_moves(pairs):
        moves = [{"name": n, "was": int(a), "now": int(b), "diff": int(b) - int(a)} for n, a, b in pairs if a and b and int(a) != int(b)]
        moves.sort(key=lambda m: -abs(m["diff"]))
        return {"count": len(moves), "min": min((m["diff"] for m in moves), default=0), "max": max((m["diff"] for m in moves), default=0),
                "examples": moves[:5]}

    def _preview(conn, channel, settings, parsed, ref, new_off, new_marks_day, day, new_mode=None):
        """{gone, came, before, after, by_brand, prices, warning, big}. `new_marks_day`: the corrections as they would be on `day`."""
        if parsed is None:
            raise ValueError("нет выгрузки поставщика")
        account_id = channels.account_of(channel)
        if account_id is not None:
            before = connections.effective_settings(conn, account_id, settings)
            base = connections.effective_settings(conn, account_id, settings, account_brands=False)
            before = dataclasses.replace(before, pricing=channels.priced(settings, channels.marks_on(conn, channel, day)).pricing)
            after = dataclasses.replace(channels.narrowed(base, new_off), pricing=channels.priced(settings, new_marks_day).pricing)
            if ref is None:
                raise ValueError("нет справочника Авито")
            p = account_brands.preview(conn, account_id, settings, parsed, ref, set(), now().date(), now=now() + timedelta(hours=3),
                                       after_eff=after, before_eff=before)
            p["before"], p["after"] = p["before_ads"], p["after_ads"]
            p["big"] = bool(p["warning"]) or (p["before_ads"] > 0 and p["gone"] >= channels.BIG_CUT * p["before_ads"])
            return p
        from .. import site_catalog
        offers = _offers(parsed)
        mode = channels.site_price_mode(conn) if new_mode is None else new_mode
        was = site_catalog.build(conn, offers, settings, site=channels.site_settings(conn, settings, offers, day=day))
        will_marks = new_marks_day if mode == "own" else (channels.marks_on(conn, mode, day) if channels.account_of(mode) is not None else {})
        will = site_catalog.build(conn, offers, settings, site=channels.site_settings(conn, settings, offers, off=new_off, mode=mode,
                                                                                    marks=will_marks))
        gone, came = Counter(), Counter()
        for g in set(was) - set(will):
            gone[was[g][1]["brand_key"]] += 1
        for g in set(will) - set(was):
            came[will[g][1]["brand_key"]] += 1
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        prices = _price_moves([(was[g][0]["title"], was[g][0]["offer"]["price"], will[g][0]["offer"]["price"]) for g in set(was) & set(will)])
        n_gone = sum(gone.values())
        return {"gone": n_gone, "came": sum(came.values()), "before": len(was), "after": len(will), "warning": "", "prices": prices,
                "big": len(was) > 0 and n_gone >= channels.BIG_CUT * len(was),
                "by_brand": [{"label": account_brands.label(k, suppliers), "gone": gone.get(k, 0), "came": came.get(k, 0)}
                             for k in sorted(set(gone) | set(came), key=lambda k: account_brands.label(k, suppliers))]}

    def _digest(*parts) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=lambda v: sorted(v) if isinstance(v, set) else str(v))
                              .encode("utf-8")).hexdigest()[:16]

    # --- pages ------------------------------------------------------------------------------------------------------------------------

    def _all_channels(conn):
        out = [channels.avito(a["id"]) for a in connections.list_feed_accounts(conn)]
        return out + [channels.SITE]

    @app.route("/settings/channels")
    @login_required
    def settings_channels_page():
        conn = get_conn()
        today = channels.moscow_day()
        cards = []
        for channel in _all_channels(conn):
            off = channels.offs(conn, channel)
            account_id = channels.account_of(channel)
            if account_id is not None:
                account = connections.get_account(conn, account_id)
                count, status = store.count_published_ads(conn, account_id), ("выгружается" if account and account["live"] else "публикация выключена")
                price = len(channels.marks_on(conn, channel, today))
                price_text = ("своих поправок: %d" % price) if price else "как общие"
            else:
                count = conn.execute("SELECT COUNT(*) FROM site_catalog WHERE removed_rev = 0").fetchone()[0]
                status = "каталог сайта"
                mode = channels.site_price_mode(conn)
                price_text = {"general": "как общие наценки", "own": "своя наценка"}.get(mode) or ("как на Авито: " + _name(conn, mode))
            blocks = channels.summary(off)
            if channel == channels.SITE and not store.get_state(conn, channels.SITE_MOVED_KEY):
                from .. import site_filters
                rule = site_filters.saved(conn)
                if rule and rule["mode"] == "own":                     # the choice of PR #198, read as the site's blocks
                    blocks = {b: "прежнее правило" for b in channels.BLOCKS}
            cards.append({"key": _key_of(channel), "name": _name(conn, channel), "count": count, "status": status,
                          "blocks": blocks, "price": price_text,
                          "planned": len(channels.planned(conn, channel, today))})
        return render_template("settings_channels.html", tab="channels", cards=cards, block_names=channels.BLOCK_NAMES)

    def _render(conn, channel, tab, settings, parsed, *, off=None, marks=None, valid_from="", mode=None, preview=None, error="", seen=""):
        today = channels.moscow_day()
        stored_off = channels.site_offs(conn, _offers(parsed) if parsed else None) if channel == channels.SITE else channels.offs(conn, channel)
        off = stored_off if off is None else off
        marks = channels.marks_on(conn, channel, today) if marks is None else marks
        mode = channels.site_price_mode(conn) if mode is None else mode
        universe = _universe(conn, settings, parsed, off)
        accounts = [{"channel": channels.avito(a["id"]), "name": connections.display_name(conn, a["id"])}
                    for a in connections.list_feed_accounts(conn)]
        history = []
        if tab == "history":
            history = channels.history(conn, channel, today)
            for at, who, action, detail in conn.execute(
                    "SELECT at, author, action, detail FROM audit WHERE action IN ('channel_export','account_brands','site_price_mode') "
                    "AND (detail LIKE ? OR detail LIKE ? OR action = 'site_price_mode') ORDER BY id DESC LIMIT 500",
                    ('%%"channel": "%s"%%' % channel, '%%"account_id": %s,%%' % (channels.account_of(channel) or -1))).fetchall():
                d = json.loads(detail or "{}")
                if action == "account_brands" and channels.avito(d.get("account_id", 0)) == channel:
                    what = "Бренд %s: %s" % (d.get("brand"), "выгружается" if d.get("on") else "не выгружается")
                elif action == "channel_export" and d.get("channel") == channel:
                    what = "%s: %s%s" % (channels.BLOCK_NAMES.get(d.get("block"), d.get("block")),
                                         ("не выгружать " + ", ".join(d.get("off") or [])) if d.get("off") else "",
                                         ((" · " if d.get("off") else "") + "вернуть " + ", ".join(d.get("on") or [])) if d.get("on") else "")
                elif action == "site_price_mode" and channel == channels.SITE:
                    what = "Цена на сайте: %s → %s" % (d.get("was"), d.get("mode"))
                else:
                    continue
                history.append({"at": at, "author": who, "label": what, "status": "export", "id": None})
            history.sort(key=lambda r: r["at"] or "", reverse=True)
        return render_template(
            "settings_channel.html", tab="channels", ctab=tab, key=_key_of(channel), channel=channel, name=_name(conn, channel),
            is_site=channel == channels.SITE, account_id=channels.account_of(channel), universe=universe, off=off, stored_off=stored_off,
            block_names=channels.BLOCK_NAMES, rows=_price_rows(settings, marks), all_delta=marks.get(channels.ALL, 0.0),
            seasons=channels.SEASONS, sizes=channels.SIZES, valid_from=valid_from, today=today,
            planned=channels.planned(conn, channel, today), key_label=channels.key_label, mode=mode, accounts=accounts,
            others=[{"key": _key_of(c), "name": _name(conn, c)} for c in _all_channels(conn) if c != channel],
            preview=preview, error=error, seen=seen, history=history, no_loads=parsed is None,
            differs=any(m for m in marks.values()))

    @app.route("/settings/channels/<key>")
    @login_required
    def settings_channel_page(key):
        conn = get_conn()
        channel = _channel(key)
        settings = active_settings(conn)
        parsed, _ref = _loads(conn, settings)
        tab = request.args.get("tab", "export")
        tab = tab if tab in ("export", "prices", "history") else "export"
        marks = None
        copy = request.args.get("copy", "")
        if tab == "prices" and copy:                         # «Скопировать с канала…»: the form filled, nothing saved
            marks = channels.marks_on(conn, _channel(copy), channels.moscow_day())
            flash("Заполнено поправками канала «%s». Проверьте и сохраните." % _name(conn, _channel(copy)))
        return _render(conn, channel, tab, settings, parsed, marks=marks)

    def _save_flow(key, tab):
        conn = get_conn()
        channel = _channel(key)
        settings = active_settings(conn)
        parsed, ref = _loads(conn, settings)
        today = channels.moscow_day()
        stored_off = channels.site_offs(conn, _offers(parsed) if parsed else None) if channel == channels.SITE else channels.offs(conn, channel)
        off, marks, valid_from, mode = stored_off, None, "", None
        try:
            if tab == "export":
                off = _form_offs(_universe(conn, settings, parsed, stored_off), stored_off)
                day, current = today, channels.marks_on(conn, channel, today)
                new_marks_day = current
                changed = off != stored_off
            else:
                valid_from = _valid_from(today)
                day = valid_from or today
                wanted = _form_marks(settings)
                marks = {k: v for k, v in wanted.items() if v}
                base_day = channels.marks_on(conn, channel, day)
                new_marks_day = dict(base_day)
                for k, v in wanted.items():
                    if v:
                        new_marks_day[k] = v
                    else:
                        new_marks_day.pop(k, None)
                if channel == channels.SITE:
                    mode = request.form.get("price_mode", "general")
                    if mode not in ("general", "own") and channels.account_of(mode) is None:
                        raise ValueError("Неизвестный вариант цены сайта.")
                changed = new_marks_day != base_day or (mode is not None and mode != channels.site_price_mode(conn))
        except ValueError as err:
            return _render(conn, channel, tab, settings, parsed, off=off, marks=marks, valid_from=request.form.get("valid_from", ""),
                           mode=mode, error=str(err))
        if not changed:
            flash("Изменений нет.")
            return redirect("/settings/channels/%s?tab=%s" % (key, tab))
        seen = _digest(tab, off, sorted(new_marks_day.items()), valid_from, mode)
        preview, perr = None, ""
        try:
            preview = _preview(conn, channel, settings, parsed, ref, off, new_marks_day, day, new_mode=mode)
        except Exception as err:                       # no unload or reference here: saving is still possible, said so
            perr = "Не удалось посчитать, что изменится (%s). Сохранить можно: применится в ближайший цикл." % err
        if preview is None and tab == "export" and any(off[b] - stored_off[b] for b in channels.BLOCKS):
            preview = {"error": perr, "big": True, "gone": "?"}             # not counted: switching off needs the tick all the same
        do = request.form.get("do")
        if do != "save" or request.form.get("seen") != seen:
            return _render(conn, channel, tab, settings, parsed, off=off, marks=marks, valid_from=valid_from, mode=mode,
                           preview=preview or {"error": perr}, seen=seen)
        if preview and preview.get("big") and request.form.get("ack") != "1":
            return _render(conn, channel, tab, settings, parsed, off=off, marks=marks, valid_from=valid_from, mode=mode, preview=preview,
                           seen=seen, error="Отметьте «Понимаю, снимется …» — изменение снимает много позиций.")
        if tab == "export":
            said = channels.set_offs(conn, channel, off, now_iso(), author())
            flash("Сохранено: %s. Применится в ближайший цикл." % ("; ".join(said) or "без изменений"))
        else:
            if mode is not None and mode != channels.site_price_mode(conn):
                channels.set_site_price_mode(conn, mode, now_iso(), author())
            n = channels.set_marks(conn, channel, wanted, valid_from, today, now_iso(), author())
            flash(("Запланировано изменений: %d, действуют с %s; применятся сами в этот день." % (n, _ru_day(valid_from))) if valid_from
                  else "Цены канала сохранены (изменений: %d). Применятся в ближайший цикл." % n)
        conn.commit()
        return redirect("/settings/channels/%s?tab=%s" % (key, tab))

    @app.route("/settings/channels/<key>/export", methods=["POST"])
    @login_required
    def settings_channel_export(key):
        return _save_flow(key, "export")

    @app.route("/settings/channels/<key>/prices", methods=["POST"])
    @login_required
    def settings_channel_prices(key):
        return _save_flow(key, "prices")

    @app.route("/settings/channels/<key>/plan/<int:row_id>/cancel", methods=["POST"])
    @login_required
    def settings_channel_plan_cancel(key, row_id):
        conn = get_conn()
        channel = _channel(key)
        row = conn.execute("SELECT channel FROM channel_markup WHERE id = ?", (row_id,)).fetchone()
        if row is None or row[0] != channel:
            abort(404)
        try:
            found = channels.cancel(conn, row_id, channels.moscow_day(), now_iso(), author())
            flash("План отменён: %s → %+g п. п. с %s." % (channels.key_label(found["brand"], found["season"], found["size"]), found["delta"],
                                                         _ru_day(found["valid_from"])))
        except ValueError as err:
            flash(str(err))
        return redirect("/settings/channels/%s?tab=prices" % key)
