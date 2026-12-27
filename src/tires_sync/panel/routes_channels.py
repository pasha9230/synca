"""«Настройки → Каналы продаж» (the owner 2026-12-07, plans/2026-12-07-channel-terms-plan.md; channels.py): per Avito account of the feed and
the site — «Что выгружать» (blocks «Как общие» / «Своё»), «Цены и наценки» (corrections in points over the general «Бренды и наценки»,
«Действует с», planned rows cancelled), «История». Every save goes through «было → станет» (the cycle's own decisions for an account, the
build of the catalog for the site); a big cut needs its own tick. The rights: «Настройка», as «Бренды и наценки» (owner, partner).
2026-12-08 (the owner: «всё ещё не гибкий»): «+ Добавить канал» (an Avito account the way «Подключения» add it, another site, an own
channel with a link to its file, channel_feed.py), rename, switch off, remove an empty new one; «Свои бренды» of a channel: a brand the
general settings do not carry, its own percent, this channel only.
2026-12-08 (the owner: one section «Каналы продаж»): the general «Бренды и наценки» are its tab «Общие настройки» (routes_drafts,
/settings/channels/general; /settings/brands leads there), and every channel has «Бренды и условия»: every brand on/off, its condition
(the corrections of «Цены и наценки», shown with the % they make), the sections of the supplier — one «Проверить и сохранить». The
panel of the client (B2B, «b2b») is a channel too: its brands, its conditions over a base (the general % or an Avito account's)."""
from __future__ import annotations

import dataclasses
import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from flask import Response, abort, current_app, flash, redirect, render_template, request

from .. import account_brands, channel_feed, channels, connections, store
from . import channel_brands_tab
from ..settings_store import active_settings
from .common import SUMS_PAGES, author, changed_after_check, get_conn, has_right, login_required, now, now_iso, shows


# a channel's correction or own brand's markup with the sale price (public) gives the purchase back (2026-12-27): «Свои бренды», the old
# «Цены и наценки» and «Отменить план» are nothing but %s; «Бренды и условия» stays, without them (_save_flow keeps the stored ones)
SUMS_PAGES.update({"settings_channel_brands": "purchase", "settings_channel_prices": "purchase", "settings_channel_plan_cancel": "purchase"})


def _ru_day(day: str) -> str:
    try:
        return date.fromisoformat(day).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return day or "с самого начала"


def register(app) -> None:
    app.jinja_env.filters["ru_day"] = _ru_day

    def _key_of(channel: str) -> str:
        if channel == channels.SITE:
            return "site"
        if channel == channels.B2B:
            return "b2b"
        if channels.extra_of(channel) is not None:
            return "ch-%d" % channels.extra_of(channel)
        return "avito-%d" % channels.account_of(channel)

    def _channel(key: str) -> str:
        if key == "site":
            return channels.SITE
        if key == "b2b":
            return channels.B2B
        if key.startswith("avito-") and key[6:].isdigit():
            account = connections.get_account(get_conn(), int(key[6:]))
            if account is not None:
                return channels.avito(account["id"])
        if key.startswith("ch-") and key[3:].isdigit() and channels.get_extra(get_conn(), int(key[3:])) is not None:
            return channels.extra_key(int(key[3:]))
        abort(404)

    def _name(conn, channel: str) -> str:
        return channels.name_of(conn, channel)

    def _is_bot(conn, channel: str) -> bool:
        found = channels.extra_of(channel)
        row = channels.get_extra(conn, found) if found is not None else None
        return bool(row and row["kind"] == channels.BOT)

    def _bot_mode(conn, extra) -> str:
        if not extra or extra["kind"] != channels.BOT:
            return ""
        from .. import bot
        return bot.mode(conn)

    def _feed_url(row) -> str:
        return "%schannel-feed/%s.xml" % (request.url_root, row["token"])

    def _loads(conn, settings):
        """(parsed, ref) as the cycle reads them; (None, None) when they cannot be read (no unload yet): the page still opens."""
        from .data import load_merged, load_reference
        try:
            return load_merged(conn, settings, app.config["UNLOAD_PATH"]), load_reference(app.config["REFERENCE_PATH"])
        except Exception:
            return None, None

    def _offers(parsed):
        return list((getattr(parsed, "offers", None) or {}).values())

    # --- after a save: what applies now (the owner 2026-12-25: «ничего не сохраняется и не применяется») -----------------------------

    def _load_stamp():
        """(the UTC time the first supplier's stored unload was downloaded, whether it is older than a day) — (None, False) unknown.
        A day is the floor of suppliers.file_is_stale: the cycle reads a new unload every few minutes, a day without one means it stopped."""
        from ..suppliers import file_is_stale
        from .feed_update import unload_age
        raw = unload_age(app.config["UNLOAD_PATH"])
        try:
            at = datetime.fromisoformat(raw) if raw else None
        except ValueError:
            at = None
        if at is None:
            return None, False
        if at.tzinfo is not None:
            at = at.astimezone(timezone.utc).replace(tzinfo=None)
        return at, file_is_stale(at, now(), 0)

    def _msk(at) -> str:
        return (at + timedelta(hours=3)).strftime("%d.%m.%Y %H:%M") if at else "?"

    def _applied(conn, channel, parsed, ref) -> str:
        """The words after «Сохранено…». The site: its catalog rebuilt at once from the unload read for «было → станет» (the stock and the
        prices of that unload, only the choice of the channel new) — the cycle does it too, but it may stand (the supplier's stocktaking
        2026-12-21). An Avito account: its feed changes only in the cycle; when the unload is old, said so."""
        at, stale = _load_stamp()
        if channel == channels.SITE:
            from .. import site_api, site_catalog
            if parsed is None:
                return "Сайт обновится, когда выгрузка поставщика снова прочитается."
            if not site_api.has_key(conn):
                return "Сайт не подключён («Подключения → Сайт»): каталог сайта не ведётся."
            try:
                done = site_catalog.refresh_from(conn, parsed, active_settings(conn), ref,
                                                 (now() + timedelta(hours=3)).isoformat(timespec="seconds"))
                conn.commit()
            except Exception as err:                     # noqa: BLE001 - the settings are saved all the same; the cycle will apply them
                conn.rollback()
                current_app.logger.exception("site catalog after a channel save")
                return "Сайт сейчас не обновлён (%s): обновится в ближайший цикл фида." % type(err).__name__
            if done and done.get("skipped"):
                return "Выгрузка поставщика пуста — каталог сайта не менялся."
            moved = (" Изменено позиций: %d, снято: %d." % (done["changed"], done["removed"])) if done and (
                done.get("changed") or done.get("removed")) else " Позиции сайта не изменились."
            return "Сайт обновлён по выгрузке поставщика от %s.%s" % (_msk(at), moved)
        if channels.account_of(channel) is not None and stale:
            return "Выгрузка поставщика не обновляется с %s — в фид Авито попадёт после неё." % _msk(at)
        return "Применится в ближайший цикл."

    def _last_saved(conn, channel) -> str:
        """« (последняя запись — 25.12.2026 14:05)» from the audit of the channel's settings, or nothing."""
        row = conn.execute(
            "SELECT at FROM audit WHERE action IN ('channel_export','channel_markup','channel_markup_cancel','channel_brand',"
            "'site_price_mode','b2b_price_base','account_brands') AND (detail LIKE ? OR (action = 'site_price_mode' AND ?)) "
            "ORDER BY id DESC LIMIT 1", ('%%"channel": "%s"%%' % channel, 1 if channel == channels.SITE else 0)).fetchone()
        if not row or not row[0]:
            return ""
        try:
            at = datetime.fromisoformat(row[0])
        except ValueError:
            return ""
        return " (последняя запись — %s)" % _msk(at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at)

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
            "suppliers": [(str(s["id"]), s["name"] + ("" if s["on"] else " (поставщик выключен)"))      # off: nothing of it anywhere
                          for s in connections.list_suppliers(conn)]}
        out = {b: [{"value": v, "label": l, "count": count[b].get(v, 0)} for v, l in values[b]] for b in channels.BLOCKS}
        # 2026-12-16: a season the general «Бренды и наценки» do not publish was shown ticked («Как общие») and nothing went. Each season
        # says how many positions the general settings publish and which brands «Своё» would add (their general % of the season).
        published = Counter(o.season.value for o in offers
                            if (o.brand_key, o.season) in settings.enabled and o.brand_key not in set(settings.excluded_brands))
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        for u in out["seasons"]:
            plus = channels.added_pairs(settings, {"seasons_on": {u["value"]}, "brands": off.get("brands", set())})
            u["published"] = published.get(u["value"], 0)
            u["plus"] = sorted(account_brands.label(b, suppliers) for b, _s in plus)
            u["added"] = u["value"] in off.get("seasons_on", set()) and bool(plus)
        return out

    def _form_offs(universe, old):
        new = {b: set(v) for b, v in old.items()}            # the blocks apart from «Что выгружать» (sections…) as they are
        for block in channels.BLOCKS:
            if "m_" + block not in request.form:              # not on the form (the brands: «Бренды и условия»): kept as they are
                new[block] = set(old[block])
                continue
            if request.form.get("m_" + block) != "own":
                new[block] = set()
                if block == "seasons":
                    new["seasons_on"] = set()
                continue
            listed = {u["value"] for u in universe[block]}
            ticked = set(request.form.getlist("v_" + block))
            if block == "seasons":
                # «Своё»: a ticked season the general ones do not publish for some brand of the channel is added (seasons_on, only where
                # it adds a brand: a season the general ones publish keeps following them); a season published nowhere and not ticked
                # is not written as «не выгружать» (nothing of it goes anyway; publishing it later in the general ones still reaches here)
                silent = {u["value"] for u in universe[block] if not u.get("published") and u["value"] not in old[block]}
                new[block] = (old[block] - listed) | {v for v in listed if v not in ticked and v not in silent}
                on = set()
                for u in universe[block]:
                    v = u["value"]
                    if v not in ticked or not u.get("plus"):
                        continue
                    if not u.get("published"):                # published nowhere: the tick itself says «add»
                        on.add(v)
                    elif ("add_list_" + v) in request.form:   # published for some brands: only its own tick «добавить бренды …»
                        if request.form.get("add_" + v) == "1":
                            on.add(v)
                    elif v in old.get("seasons_on", set()):
                        on.add(v)
                new["seasons_on"] = on
                continue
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

    def _price_rows(settings, marks, base_marks=None):
        general = _general_pct(settings)
        if base_marks:                                       # the base is an Avito account's conditions: its corrections are in the base
            general = {(b, s): (round(v[0] + channels.delta_of(base_marks, b, s, "small"), 4),
                                round(v[1] + channels.delta_of(base_marks, b, s, "large"), 4)) for (b, s), v in general.items()}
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

    # --- «Свои бренды»: channel_brands_tab.py (2026-12-24) ---------------------------------------------------------------------------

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

    def _preview(conn, channel, settings, parsed, ref, new_off, new_marks_day, day, new_mode=None, new_own=None):
        """{gone, came, before, after, by_brand, prices, warning, big}. `new_marks_day`: the corrections as they would be on `day`;
        `new_own`: the own brands that would be on (None: as now)."""
        if parsed is None:
            raise ValueError("нет выгрузки поставщика")
        own_now = channels.own_on(conn, channel)
        own_new = own_now if new_own is None else new_own
        account_id = channels.account_of(channel)
        if account_id is not None:
            before = connections.effective_settings(conn, account_id, settings)
            base = connections.effective_settings(conn, account_id, settings, account_brands=False)
            before = channels.with_own(dataclasses.replace(before, pricing=channels.priced(settings, channels.marks_on(conn, channel, day)).pricing),
                                       own_now, general=settings)
            after = channels.with_own(dataclasses.replace(channels.narrowed(base, new_off), pricing=channels.priced(settings, new_marks_day).pricing),
                                      own_new, general=settings)
            if ref is None:
                raise ValueError("нет справочника Авито")
            p = account_brands.preview(conn, account_id, settings, parsed, ref, set(), now().date(), now=now() + timedelta(hours=3),
                                       after_eff=after, before_eff=before)
            p["before"], p["after"] = p["before_ads"], p["after_ads"]
            p["big"] = bool(p["warning"]) or (p["before_ads"] > 0 and p["gone"] >= channels.BIG_CUT * p["before_ads"])
            return p
        from .. import site_catalog
        offers = _offers(parsed)
        if channels.extra_of(channel) is not None:                          # an added channel: its file (channel_feed)
            row = channels.get_extra(conn, channels.extra_of(channel))
            was = channel_feed.build(conn, row, settings, offers, day=day)
            will = channel_feed.build(conn, row, settings, offers, day=day, off=new_off, marks=new_marks_day, own=own_new)
        else:
            mode = channels.site_price_mode(conn) if new_mode is None else new_mode
            was = site_catalog.build(conn, offers, settings, site=channels.site_settings(conn, settings, offers, day=day))
            will_marks = new_marks_day if mode == "own" else (channels.marks_on(conn, mode, day) if channels.account_of(mode) is not None else {})
            will = site_catalog.build(conn, offers, settings, site=channels.site_settings(conn, settings, offers, off=new_off, mode=mode,
                                                                                        marks=will_marks, own=own_new))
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

    def _b2b_preview(conn, parsed, settings, new_off, new_marks, new_base):
        """«Было → станет» of «Панель клиента»: the positions a client with no conditions of his own would see, and their prices."""
        from . import client_catalog
        from ..settings_store import get_active
        if parsed is None:
            raise ValueError("нет выгрузки поставщика")
        raw = get_active(conn)[1].get("pricing")
        was_ch = channels.b2b_terms(conn)
        will_ch = channels.b2b_terms(conn, off=new_off, marks=new_marks, base=new_base)

        def prices(ch):
            if ch.tires_off:
                return {}
            terms = client_catalog.Terms(client_catalog.ours_of(raw, ch), {}, ch.off, ch.plus)
            out = {}
            for o in _offers(parsed):
                if o.stock > 0 and client_catalog.bare_brand(o.brand_key) and not ch.hides(o):
                    price = client_catalog.client_price(terms, o)
                    if price is not None:
                        out[o.goods_id] = (o.brand_key, price, o.name)
            return out
        was, will = prices(was_ch), prices(will_ch)
        gone = Counter(was[g][0] for g in set(was) - set(will))
        came = Counter(will[g][0] for g in set(will) - set(was))
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        n_gone = sum(gone.values())
        return {"gone": n_gone, "came": sum(came.values()), "before": len(was), "after": len(will), "warning": "",
                "prices": _price_moves([(was[g][2], was[g][1], will[g][1]) for g in set(was) & set(will)]),
                "big": len(was) > 0 and n_gone >= channels.BIG_CUT * len(was),
                "by_brand": [{"label": account_brands.label(k, suppliers), "gone": gone.get(k, 0), "came": came.get(k, 0)}
                             for k in sorted(set(gone) | set(came), key=lambda k: account_brands.label(k, suppliers))]}

    # --- «Бренды и условия» (2026-12-08) -----------------------------------------------------------------------------------------------

    def _b2b_keys(conn, settings, parsed):
        """{brand key: has a condition}: every brand of the suppliers with stock and every brand with a % of ours."""
        from ..settings_store import get_active
        with_pct = {k.rpartition("|")[0] for k in (get_active(conn)[1].get("pricing") or {}) if "|" in k}
        keys = {o.brand_key for o in _offers(parsed) if o.stock > 0 and o.brand_key.strip()} if parsed else set()
        return {k: k in with_pct for k in keys | with_pct}

    def _terms_keys(conn, channel, settings, parsed, off):
        """{brand key: has a condition} of the table «Бренды и условия»: the general brands (and the ones switched off here) for a
        channel of the feed; every brand for the panel of the client."""
        if channel == channels.B2B:
            found = _b2b_keys(conn, settings, parsed)
            for k in off.get("brands", set()) | off.get("brands_on", set()):
                found.setdefault(k, False)
            return found
        return {k: True for k in account_brands.general_brands(settings) | off.get("brands", set())}

    def _terms_rows(conn, channel, settings, parsed, off, marks, base_marks=None):
        """The rows of «Бренды и условия», one per brand (its keys of the suppliers inside): on/off per key, the cells of the corrections."""
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        keys = _terms_keys(conn, channel, settings, parsed, off)
        prices = {r["brand"]: r for r in _price_rows(settings, marks, base_marks)}
        counts = Counter(o.brand_key for o in _offers(parsed)) if parsed else Counter()
        by_brand = {}
        for k, cond in keys.items():
            by_brand.setdefault(channels.clean_brand(k), []).append((k, cond))
        for b in prices:
            by_brand.setdefault(b, [])
        own = {b for b, _s in channels.own_rows(conn, channel)}
        rows = []
        for brand in sorted(by_brand):
            ks = []
            for k, cond in sorted(by_brand[brand]):
                if channel == channels.B2B and not cond:
                    on = k in off.get("brands_on", set())
                else:
                    on = k not in off.get("brands", set())
                ks.append({"key": k, "label": account_brands.label(k, suppliers), "on": on, "cond": cond, "count": counts.get(k, 0)})
            price = prices.get(brand)
            rows.append({"brand": brand, "skeys": ks, "price": price, "on": any(x["on"] for x in ks),
                         "cond": bool(price) or any(x["cond"] for x in ks),
                         "differs": bool(price and price["differs"]) or any(
                             x["on"] != (x["cond"] or channel != channels.B2B) for x in ks),
                         "count": sum(x["count"] for x in ks)})
        own_view = [{"brand": b, "label": account_brands.label(b, suppliers)} for b in sorted(own)]
        return rows, own_view

    def _form_terms_off(conn, channel, settings, parsed, old):
        """The brands (and for the panel of the client the brands with no condition switched on) and the sections, as the form left them."""
        new = {b: set(v) for b, v in old.items()}
        listed = set(request.form.getlist("t_key"))
        ticked = set(request.form.getlist("t_on"))
        keys = _terms_keys(conn, channel, settings, parsed, old)
        off_now, plus_now = set(old.get("brands", set())), set(old.get("brands_on", set()))
        for k in listed:
            if k not in keys:
                continue
            if channel == channels.B2B and not keys[k]:
                plus_now.discard(k)
                if k in ticked:
                    plus_now.add(k)
                off_now.discard(k)
            else:
                off_now.discard(k)
                if k not in ticked:
                    off_now.add(k)
        new["brands"] = off_now
        if channel == channels.B2B:
            new["brands_on"] = plus_now
        extra = channels.get_extra(conn, channels.extra_of(channel)) if channels.extra_of(channel) is not None else None
        sec = _form_sections(conn, channel, old, extra)
        for block in ("sections", "cat_on", "wheel_brands", "wheel_radii"):
            new[block] = set(sec.get(block, set()))
        return new

    def _sec_keys(channel, extra):
        """The sections of the supplier this channel's page switches (categories.CATEGORIES the channel can carry; the bot: no discs)."""
        from .. import categories
        bot = bool(extra) and extra.get("kind") == channels.BOT
        return [c for c in categories.CATEGORIES if categories.channel_has(channel, c) and not (bot and c == "wheels")]

    def _sections_view(conn, channel, off, extra, settings):
        """([{key, name, hint, on, supplier_on}] of «Разделы поставщика», the discs' block or None): the same flags as «Категории товаров»."""
        from .. import b2b_wheels, categories, wheel_channel
        from ..settings_store import get_active
        rows = []
        for c in _sec_keys(channel, extra):
            rows.append({"key": c, "name": categories.name(c), "hint": categories.CATEGORIES[c]["hint"],
                         "on": bool(categories.channel_cell(off, channel, c)), "supplier_on": categories.supplier_on(conn, "wheels", 1)
                         if c == "wheels" else any(categories.supplier_on(conn, c, s["id"]) for s in connections.list_suppliers(conn))})
        if "wheels" not in _sec_keys(channel, extra):
            return rows, None
        discs = b2b_wheels.fresh(conn, current_app.config["UNLOAD_PATH"])
        brands, radii = wheel_channel.brand_rows(conn, discs.values(), off)
        view = {"brands": brands, "radii": radii, "unload": bool(discs), "no_price": [b["label"] for b in brands if not b["priced"] and b["count"]]}
        account = channels.account_of(channel)
        if account is not None:
            view["addresses"] = len((get_active(conn)[1].get("wheel_accounts") or {}).get(str(account), []))
            view["mirror"] = wheel_channel.mirrored(conn, account)
        try:
            view["count"] = wheel_channel.count(conn, channel, off, current_app.config["UNLOAD_PATH"], settings)
        except Exception:                                   # noqa: BLE001 - the page opens all the same
            view["count"] = None
        return rows, view

    def _form_sections(conn, channel, old, extra):
        """The blocks «sections» / «cat_on» (categories.applied: one flag with «Категории товаров») and the discs' brands / diameters, as
        the form left them; a switch not on the form, or left as it was, keeps its value (nothing rewritten)."""
        from .. import categories, wheel_channel
        new = {b: set(v) for b, v in old.items()}
        if not request.form.get("sec_list"):
            return new
        ticked = set(request.form.getlist("sec_on"))
        listed = set(request.form.getlist("sec_key"))
        wanted = {}
        for c in _sec_keys(channel, extra):
            if c in listed and bool(categories.channel_cell(old, channel, c)) != (c in ticked):
                wanted[c] = c in ticked
        if wanted:
            new = categories.applied(new, channel, wanted)
        for block, key_name, on_name in ((wheel_channel.BRANDS, "wb_key", "wb_on"), (wheel_channel.RADII, "wr_key", "wr_on")):
            keys = set(request.form.getlist(key_name))
            if not keys:
                continue
            ticks = set(request.form.getlist(on_name))
            values = set(new.get(block, set()))
            for k in keys:
                values.discard(k)
                if k not in ticks:
                    values.add(k)
            new[block] = values
        return new

    def _sections_preview(conn, channel, old, new, settings):
        """Lines of «было → станет» for the sections: a section switched, the discs' count (and the brands / diameters chosen)."""
        from .. import categories, wheel_channel
        lines, gone, came = [], 0, 0
        for c in categories.CATEGORIES:
            was, will = categories.channel_cell(old, channel, c), categories.channel_cell(new, channel, c)
            if was is None or c == "wheels":
                continue
            if bool(was) != bool(will):
                lines.append({"label": "Раздел «%s»" % categories.name(c), "was": "вкл" if was else "выкл", "will": "вкл" if will else "выкл"})
        if categories.channel_cell(new, channel, "wheels") is None:
            return lines, gone, came
        changed = any(set(old.get(b, ())) != set(new.get(b, ())) for b in ("sections", categories.CAT_ON, wheel_channel.BRANDS, wheel_channel.RADII))
        if not changed:
            return lines, gone, came
        path = current_app.config["UNLOAD_PATH"]
        before, after = wheel_channel.count(conn, channel, old, path, settings), wheel_channel.count(conn, channel, new, path, settings)
        narrowed = any(set(new.get(b, ())) - set(old.get(b, ())) for b in (wheel_channel.BRANDS, wheel_channel.RADII)) or (
            categories.channel_cell(old, channel, "wheels") and not categories.channel_cell(new, channel, "wheels"))
        if before != after or before is None or bool(categories.channel_cell(old, channel, "wheels")) != bool(categories.channel_cell(new, channel, "wheels")):
            lines.append({"label": "Диски, позиций", "was": "?" if before is None else before, "will": "?" if after is None else after})
            if before is not None and after is not None:
                gone, came = max(0, before - after), max(0, after - before)
            elif narrowed:                              # not counted (no fresh unload of discs): taking off still asks for the tick
                gone = "?"
        return lines, gone, came

    def _extra_wheels(conn, row, settings):
        """() → [(disc, price)] of an added channel's file (none while «Диски» is off there: the file of before)."""
        from .. import wheel_channel
        channel = channels.extra_key(row["id"])
        return lambda: wheel_channel.for_channel(conn, channel, current_app.config["UNLOAD_PATH"], channel_feed.least(conn, row, settings))

    def _digest(*parts) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=lambda v: sorted(v) if isinstance(v, set) else str(v))
                              .encode("utf-8")).hexdigest()[:16]

    # --- pages ------------------------------------------------------------------------------------------------------------------------

    def _all_channels(conn):
        out = [channels.avito(a["id"]) for a in connections.list_feed_accounts(conn)]
        return out + [channels.SITE, channels.B2B] + [channels.extra_key(r["id"]) for r in channels.list_extra(conn)]

    @app.route("/settings/channels")
    @login_required
    def settings_channels_page():
        conn = get_conn()
        today = channels.moscow_day()
        cards = []
        for channel in _all_channels(conn):
            off = channels.offs(conn, channel)
            account_id = channels.account_of(channel)
            extra = channels.get_extra(conn, channels.extra_of(channel)) if channels.extra_of(channel) is not None else None
            kind = "Авито" if account_id is not None else ("Сайт" if extra is None else channels.KIND_NAMES.get(extra["kind"], extra["kind"]))
            if channel == channels.B2B:
                kind = "B2B"
                count, status = None, "каталог клиентов"
                base = channels.b2b_base(conn)
                price = len(channels.marks_on(conn, channel, today))
                price_text = ("как на Авито: " + _name(conn, base) if base != "general" else "как общие") + (
                    (", своих поправок: %d" % price) if price else "")
            elif extra is not None:
                count = None
                status = "выгрузка по ссылке" if extra["enabled"] else "выключен"
                if extra["kind"] == channels.BOT:
                    from .. import bot
                    status = "бот: свои настройки" if bot.mode(conn) == "own" else "бот: как сайт (эти настройки не действуют)"
                price = len(channels.marks_on(conn, channel, today))
                price_text = ("своих поправок: %d" % price) if price else "как общие"
            elif account_id is not None:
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
            own = channels.own_rows(conn, channel)
            cards.append({"key": _key_of(channel), "name": _name(conn, channel), "count": count, "status": status,
                          "blocks": blocks, "price": price_text, "kind": kind, "off": bool(extra is not None and not extra["enabled"]),
                          "own_brands": len({b for b, _s in own}), "planned": len(channels.planned(conn, channel, today))})
        return render_template("settings_channels.html", tab="channels", cards=cards, block_names=channels.BLOCK_NAMES, kinds=channels.KINDS,
                               can_add_avito=has_right("connections"))

    def _own_view(conn, channel, settings, parsed, own):
        """The rows of «Свои бренды»: the brands saved for the channel (a brand being added is in the block «+ Добавить бренд»), with the
        values of `own` (the form's, while «было → станет» is open): label, positions now, per season (small, large, on) or None, on,
        removed, why it waits."""
        stored = channels.own_rows(conn, channel)
        suppliers = {s["id"]: s["name"] for s in connections.list_suppliers(conn)}
        positions = Counter(o.brand_key for o in _offers(parsed)) if parsed else Counter()
        out = []
        for brand in sorted({b for b, _s in stored}, key=lambda k: account_brands.label(k, suppliers)):
            removed = not any(b == brand for b, _s in own)
            source = stored if removed else own
            seasons = {s: source.get((brand, s)) for s in channels.SEASONS}
            waits = sorted({channels.own_waits(settings, brand, s) for s, v in seasons.items() if v} - {""})
            out.append({"brand": brand, "label": account_brands.label(brand, suppliers), "positions": positions.get(brand, 0),
                        "seasons": seasons, "on": any(v and v[2] for v in seasons.values()), "waits": waits, "removed": removed})
        return out

    def _render(conn, channel, tab, settings, parsed, *, off=None, marks=None, valid_from="", mode=None, preview=None, error="", seen="",
                own=None, new_brand=None, base=None, pending=None, picked=None):
        today = channels.moscow_day()
        base = channels.b2b_base(conn) if base is None else base
        stored_off = channels.site_offs(conn, _offers(parsed) if parsed else None) if channel == channels.SITE else channels.offs(conn, channel)
        off = stored_off if off is None else off
        marks = channels.marks_on(conn, channel, today) if marks is None else marks
        mode = channels.site_price_mode(conn) if mode is None else mode
        universe = _universe(conn, settings, parsed, off)
        extra = channels.get_extra(conn, channels.extra_of(channel)) if channels.extra_of(channel) is not None else None
        candidates, feed_count = [], None
        if tab == "feed" and extra is not None and parsed is not None:
            try:
                feed_count = channel_feed.cached(conn, extra, settings, lambda: (_offers(parsed), _loads(conn, settings)[1],
                                                                                 store.load_brand_map(conn)), _extra_wheels(conn, extra, settings))[1]
            except Exception:                                   # the page opens all the same
                feed_count = None
        bview = None
        if tab == "brands":                                  # «Свои бренды» (2026-12-24): blocks, many at once, without numbers
            bview = channel_brands_tab.view(conn, channel, settings, _offers(parsed) if parsed else (), _all_channels(conn),
                                            lambda c: _name(conn, c), own=own, pending=pending)
            bview["picked"] = set(picked or ())
        accounts = [{"channel": channels.avito(a["id"]), "name": connections.display_name(conn, a["id"])}
                    for a in connections.list_feed_accounts(conn)]
        history = []
        if tab == "history":
            history = channels.history(conn, channel, today)
            for at, who, action, detail in conn.execute(
                    "SELECT at, author, action, detail FROM audit WHERE action IN ('channel_export','account_brands','site_price_mode',"
                    "'channel_brand','sales_channel','b2b_price_base') "
                    "AND (detail LIKE ? OR detail LIKE ? OR action = 'site_price_mode') ORDER BY id DESC LIMIT 500",
                    ('%%"channel": "%s"%%' % channel, '%%"account_id": %s,%%' % (channels.account_of(channel) or -1))).fetchall():
                d = json.loads(detail or "{}")
                if action == "account_brands" and channels.avito(d.get("account_id", 0)) == channel:
                    what = "Бренд %s: %s" % (d.get("brand"), "выгружается" if d.get("on") else "не выгружается")
                elif action == "channel_export" and d.get("channel") == channel:
                    what = channels.export_words(d.get("block"), d.get("off") or [], d.get("on") or [])
                    what = what[:1].upper() + what[1:]
                elif action == "b2b_price_base" and channel == channels.B2B:
                    what = "Основа цены панели клиента: %s → %s" % (d.get("was_name") or channels.base_label(conn, d.get("was") or ""),
                                                                   d.get("mode_name") or channels.base_label(conn, d.get("mode") or ""))
                elif action == "site_price_mode" and channel == channels.SITE:
                    what = "Цена на сайте: %s → %s" % (d.get("was_name") or channels.base_label(conn, d.get("was") or ""),
                                                       d.get("mode_name") or channels.base_label(conn, d.get("mode") or ""))
                elif action == "channel_brand" and d.get("channel") == channel and "pending" in d:
                    what = "Свой бренд %s: %s" % (d.get("brand"), "добавлен без наценки — не выгружается, пока её нет" if d["pending"]
                                                  else "больше не ждёт наценку")
                elif action == "channel_brand" and d.get("channel") == channel:
                    def pct(v):
                        return ("%g / %g %%%s" % (v[0], v[1], "" if v[2] else ", выкл")) if v else "нет"
                    what = "Свой бренд %s · %s: %s → %s" % (d.get("brand"), channels.SEASONS.get(d.get("season"), d.get("season")),
                                                         pct(d.get("was")), pct(d.get("now")))
                elif action == "sales_channel" and d.get("channel") == channel:
                    what = {"add": "Канал добавлен: «%s»" % d.get("name"), "rename": "Название: «%s» → «%s»" % (d.get("was"), d.get("name")),
                            "on": "Канал включён", "off": "Канал выключен"}.get(d.get("action"), d.get("action"))
                else:
                    continue
                history.append({"at": at, "author": who, "label": what, "status": "export", "id": None})
            history.sort(key=lambda r: r["at"] or "", reverse=True)
        terms_rows, own_view = ([], [])
        if tab == "terms":
            terms_rows, own_view = _terms_rows(conn, channel, settings, parsed, off, marks,
                                               channels.marks_on(conn, base, today) if channel == channels.B2B and base != "general" else None)
        sec_rows, wheel_view = (_sections_view(conn, channel, off, extra, settings) if tab == "terms" else ([], None))
        pct = shows("purchase")
        if not pct:                                         # no correction, no general %, no plan: the switches and the sections stay
            terms_rows = [dict(r, price=None) for r in terms_rows]
            history = [dict(h, was=None, delta=None) if h.get("status") != "export" else h for h in history]
        return render_template(
            "settings_channel.html", tab="channels", ctab=tab, is_b2b=channel == channels.B2B, terms_rows=terms_rows, own_view=own_view,
            base=base, sec_rows=sec_rows, wheel_view=wheel_view, key=_key_of(channel), channel=channel, name=_name(conn, channel),
            is_site=channel == channels.SITE, account_id=channels.account_of(channel), universe=universe, off=off, stored_off=stored_off,
            block_names=channels.BLOCK_NAMES, rows=_price_rows(settings, marks) if pct else [], all_delta=marks.get(channels.ALL, 0.0) if pct else 0.0,
            shows_pct=pct,
            seasons=channels.SEASONS, sizes=channels.SIZES, valid_from=valid_from, today=today,
            planned=channels.planned(conn, channel, today) if pct else [], key_label=channels.key_label, mode=mode, accounts=accounts,
            others=[{"key": _key_of(c), "name": _name(conn, c)} for c in _all_channels(conn) if c != channel],
            preview=preview, error=error, seen=seen, history=history, no_loads=parsed is None,
            differs=pct and any(m for m in marks.values()), extra=extra, feed_url=_feed_url(extra) if extra else "", kinds=channels.KIND_NAMES,
            own_rows=_own_view(conn, channel, settings, parsed, channels.own_rows(conn, channel) if own is None else own) if tab != "brands" else [],
            candidates=candidates, new_brand=new_brand or {}, pct_limits=(channels.PCT_MIN, channels.PCT_MAX), bview=bview,
            general_brands=account_brands.general_brands(settings), can_add_avito=has_right("connections"), feed_count=feed_count,
            is_empty=channels.is_empty(conn, channel), bot_mode=_bot_mode(conn, extra))

    @app.route("/settings/channels/<key>")
    @login_required
    def settings_channel_page(key):
        conn = get_conn()
        channel = _channel(key)
        settings = active_settings(conn)
        parsed, _ref = _loads(conn, settings)
        tab = request.args.get("tab", "terms")
        tab = {"prices": "terms"}.get(tab, tab)              # «Цены и наценки» are in «Бренды и условия» since 2026-12-08
        tab = tab if tab in ("terms", "export", "brands", "feed", "history") else "terms"
        if tab == "feed" and (channels.extra_of(channel) is None or _is_bot(conn, channel)):
            tab = "terms"
        if (channel == channels.B2B and tab in ("export", "brands")) or (tab == "brands" and not shows("purchase")):
            tab = "terms"
        marks = None
        copy = request.args.get("copy", "")
        if tab == "terms" and copy and shows("purchase"):   # «Скопировать с канала…»: the form filled, nothing saved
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
        off, marks, valid_from, mode, base = stored_off, None, "", None, None
        stored_own, own, new_brand, new_own = channels.own_rows(conn, channel), None, None, None
        stored_pending, pending, added = channels.pending(conn, channel), None, []
        wanted = {}
        if channel == channels.B2B and tab in ("export", "brands"):
            abort(404)
        try:
            if tab == "brands":
                day, new_marks_day = today, channels.marks_on(conn, channel, today)
                own, pending, added = channel_brands_tab.parse(conn, channel, settings, _offers(parsed) if parsed else (), request.form,
                                                               _all_channels(conn))
                new_brand = {"brand": ""}
                new_own = {k: (a, z) for k, (a, z, on) in own.items() if on}
                changed = own != stored_own or pending != stored_pending
            elif tab == "export":
                off = _form_offs(_universe(conn, settings, parsed, stored_off), stored_off)
                day, current = today, channels.marks_on(conn, channel, today)
                new_marks_day = current
                changed = off != stored_off
            else:
                if tab == "terms":
                    off = _form_terms_off(conn, channel, settings, parsed, stored_off)
                valid_from = _valid_from(today)
                day = valid_from or today
                wanted = _form_marks(settings) if shows("purchase") else {}      # its form has no %: the stored ones stay
                marks = {k: v for k, v in wanted.items() if v}
                base_day = channels.marks_on(conn, channel, day)
                new_marks_day = dict(base_day)
                for k, v in wanted.items():
                    if v:
                        new_marks_day[k] = v
                    else:
                        new_marks_day.pop(k, None)
                if channel == channels.SITE and (tab == "prices" or "price_mode" in request.form):
                    mode = request.form.get("price_mode", "general")
                    if mode not in ("general", "own") and channels.account_of(mode) is None:
                        raise ValueError("Неизвестный вариант цены сайта.")
                if channel == channels.B2B and "b2b_base" in request.form:
                    base = request.form.get("b2b_base", "general")
                    if base != "general" and (channels.account_of(base) is None
                                              or connections.get_account(conn, channels.account_of(base)) is None):
                        raise ValueError("Неизвестная основа цены панели клиента.")
                changed = (new_marks_day != base_day or (mode is not None and mode != channels.site_price_mode(conn))
                           or (base is not None and base != channels.b2b_base(conn)) or off != stored_off)
        except ValueError as err:
            raw = channel_brands_tab.raw_rows(conn, channel, request.form) if tab == "brands" else None
            return _render(conn, channel, "terms" if tab == "prices" else tab, settings, parsed, off=off, marks=marks,
                           valid_from=request.form.get("valid_from", ""), base=base,
                           mode=mode, error=str(err), new_brand=_typed_brand(), own=raw,
                           pending=(((stored_pending | set(request.form.getlist("row"))) - {b for b, _s in raw}
                                     - {b for b in request.form.getlist("row") if request.form.get("del|" + b) == "1"})
                                    if tab == "brands" else None),
                           picked=request.form.getlist("add") + request.form.getlist("copy"))
        page = "terms" if tab == "prices" else tab
        if not changed:
            flash("Уже сохранено%s: в форме то же, что записано." % _last_saved(conn, channel))
            return redirect("/settings/channels/%s?tab=%s" % (key, page))
        seen = _digest(tab, off, sorted(new_marks_day.items()), valid_from, mode, sorted((own or {}).items()), base, sorted(pending or ()))
        preview, perr = None, ""
        try:
            if channel == channels.B2B:
                preview = _b2b_preview(conn, parsed, settings, off, new_marks_day, base if base is not None else channels.b2b_base(conn))
            else:
                preview = _preview(conn, channel, settings, parsed, ref, off, new_marks_day, day, new_mode=mode, new_own=new_own)
            if tab == "brands":
                low = sorted({b for (b, _s), (a, z, on) in own.items() if on and min(a, z) <= 0})
                if low:
                    preview["low"] = "Наценка 0 %% или меньше — цена не выше закупки: %s." % ", ".join(low)
        except Exception as err:                       # no unload or reference here: saving is still possible, said so
            perr = "Не удалось посчитать, что изменится (%s). Сохранить можно: применится в ближайший цикл." % err
        if preview is None and tab in ("export", "terms") and (any(off[b] - stored_off[b] for b in channels.BLOCKS)
                                                             or off.get("sections", set()) - stored_off.get("sections", set())):
            preview = {"error": perr, "big": True, "gone": "?"}             # not counted: switching off needs the tick all the same
        if preview is None and tab == "brands" and set(channels.own_on(conn, channel)) - set(new_own):
            preview = {"error": perr, "big": True, "gone": "?"}
        if tab == "terms":                              # «Разделы поставщика» (2026-12-24): a section switched, the discs' count
            try:
                sec_lines, sec_gone, _sec_came = _sections_preview(conn, channel, stored_off, off, settings)
            except Exception as err:                    # noqa: BLE001 - not counted: said so, saving is still possible
                sec_lines, sec_gone = [{"label": "Разделы поставщика", "was": "?", "will": "не посчитано (%s)" % err}], 0
            if sec_lines:
                preview = dict(preview or {"error": perr})
                preview["sections"] = sec_lines
                off_now = any(l["will"] in ("выкл", 0) or l["will"] == "?" for l in sec_lines)
                if sec_gone or (off_now and any(l["was"] not in (0, "выкл") for l in sec_lines)):
                    preview["big"] = True
                    if sec_gone == "?":
                        preview["gone"] = "?"
                    elif isinstance(preview.get("gone"), int):
                        preview["gone"] += sec_gone
                    elif "gone" not in preview:
                        preview["gone"] = sec_gone or "?"
        do = request.form.get("do")
        if do != "save" or request.form.get("seen") != seen:
            if changed_after_check(request.form, seen):      # changed after «Проверить»: said in the window, nothing written
                preview = dict(preview or {"error": perr}, changed_after=True)
            return _render(conn, channel, page, settings, parsed, off=off, marks=marks, valid_from=valid_from, mode=mode, base=base,
                           preview=preview or {"error": perr}, seen=seen, own=own, new_brand=new_brand, pending=pending)
        if preview and preview.get("big") and request.form.get("ack") != "1":
            return _render(conn, channel, page, settings, parsed, off=off, marks=marks, valid_from=valid_from, mode=mode, preview=preview,
                           base=base, seen=seen, error="Отметьте «Понимаю, снимется …» — изменение снимает много позиций.", own=own,
                           new_brand=new_brand, pending=pending)
        if tab == "brands":
            n = channels.set_own(conn, channel, own, now_iso(), author()) + channels.set_pending(conn, channel, pending, now_iso(), author())
            waiting = len(pending)
            said = "Свои бренды канала сохранены (изменений: %d).%s" % (
                n, (" Ждут наценку и пока не выгружаются: %d." % waiting) if waiting else "")
            planned_only = False
        elif tab == "export":
            said = "Сохранено: %s." % ("; ".join(channels.set_offs(conn, channel, off, now_iso(), author())) or "без изменений")
            planned_only = False
        else:
            offs_said = channels.set_offs(conn, channel, off, now_iso(), author()) if off != stored_off else []
            mode_moved = mode is not None and mode != channels.site_price_mode(conn)
            if mode_moved:
                channels.set_site_price_mode(conn, mode, now_iso(), author())
            if base is not None and base != channels.b2b_base(conn):
                channels.set_b2b_base(conn, base, now_iso(), author())
            n = channels.set_marks(conn, channel, wanted, valid_from, today, now_iso(), author())
            planned_only = bool(valid_from and n and not offs_said and not mode_moved)
            said = (("Запланировано изменений условий: %d, действуют с %s; применятся сами в этот день." % (n, _ru_day(valid_from)))
                    if valid_from and n else "Сохранено (изменений условий: %d%s)." % (n, ("; " + "; ".join(offs_said)) if offs_said else ""))
        conn.commit()
        flash(said if planned_only else "%s %s" % (said, _applied(conn, channel, parsed, ref)))
        return redirect("/settings/channels/%s?tab=%s" % (key, page))

    def _typed_brand():
        out = {"brand": " ".join((request.form.get("new_brand") or "").split())}
        for season in channels.SEASONS:
            small, large = request.form.get("n|%s|small" % season, ""), request.form.get("n|%s|large" % season, "")
            if small or large:
                out[season] = (small, large)
        return out

    @app.route("/settings/channels/<key>/brands", methods=["POST"])
    @login_required
    def settings_channel_brands(key):
        return _save_flow(key, "brands")

    # --- the channels themselves: add, rename, switch off, remove (2026-12-08) --------------------------------------------------------

    @app.route("/settings/channels/add", methods=["POST"])
    @login_required
    def settings_channels_add():
        conn = get_conn()
        kind = request.form.get("kind", "")
        name = request.form.get("name", "")
        try:
            if kind == "avito":                         # the way «Подключения» add an account; its keys are entered there
                if not has_right("connections"):
                    abort(403)
                new_id = connections.create_account(conn, name, now_iso(), author())
                conn.commit()
                flash("Аккаунт Авито добавлен. Подключите его: ключи и адреса — здесь, в «Подключениях». Публикация выключена, пока вы её не включите.")
                return redirect("/connections/avito/%d" % new_id)
            new_id = channels.add_extra(conn, kind, name, now_iso(), author())
            conn.commit()
            flash("Канал «%s» добавлен. Выберите, что выгружать и по какой цене; ссылка на файл — во вкладке «Выгрузка»." % name.strip())
            return redirect("/settings/channels/ch-%d?tab=feed" % new_id)
        except ValueError as err:
            flash(str(err))
            return redirect("/settings/channels")

    @app.route("/settings/channels/<key>/rename", methods=["POST"])
    @login_required
    def settings_channel_rename(key):
        conn = get_conn()
        channel = _channel(key)
        try:
            channels.rename(conn, channel, request.form.get("name", ""), now_iso(), author())
            conn.commit()
            flash("Название сохранено.")
        except ValueError as err:
            flash(str(err))
        if request.form.get("back") == "list":
            return redirect("/settings/channels")
        return redirect("/settings/channels/%s%s" % (key, "?tab=feed" if channels.extra_of(channel) is not None else ""))

    @app.route("/settings/channels/<key>/switch", methods=["POST"])
    @login_required
    def settings_channel_switch(key):
        conn = get_conn()
        channel = _channel(key)
        if channels.extra_of(channel) is None or _is_bot(conn, channel):     # the bot's channel: on/off in «Подключения → Боты»
            abort(404)
        on = request.form.get("on") == "1"
        channels.set_extra_enabled(conn, channels.extra_of(channel), on, now_iso(), author())
        conn.commit()
        flash("Канал включён: файл снова отдаётся по ссылке." if on else "Канал выключен: по ссылке файл больше не отдаётся. Настройки и история сохранены.")
        return redirect("/settings/channels/%s?tab=feed" % key)

    @app.route("/settings/channels/<key>/delete", methods=["POST"])
    @login_required
    def settings_channel_delete(key):
        conn = get_conn()
        channel = _channel(key)
        if channels.extra_of(channel) is None or _is_bot(conn, channel):     # the bot's channel: on/off in «Подключения → Боты»
            abort(404)
        try:
            channels.delete_extra(conn, channels.extra_of(channel), now_iso(), author())
            conn.commit()
            flash("Канал удалён.")
            return redirect("/settings/channels")
        except ValueError as err:
            flash(str(err))
            return redirect("/settings/channels/%s?tab=feed" % key)

    @app.route("/channel-feed/<token>.xml")
    def channel_feed_public(token):
        """The file of an added channel: no sign-in, its own token in the address (as the feed of an account); off: nothing."""
        conn = get_conn()
        row = channels.by_token(conn, token) if len(token) == 32 else None
        if row is None or not row["enabled"] or row["kind"] == channels.BOT:          # the bot has no file
            abort(404)
        settings = active_settings(conn)

        def load():
            parsed, ref = _loads(conn, settings)
            if parsed is None:
                abort(503)
            return _offers(parsed), ref, store.load_brand_map(conn)
        body, _n = channel_feed.cached(conn, row, settings, load, _extra_wheels(conn, row, settings))
        return Response(body, mimetype="application/xml")

    @app.route("/settings/channels/<key>/export", methods=["POST"])
    @login_required
    def settings_channel_export(key):
        return _save_flow(key, "export")

    @app.route("/settings/channels/<key>/prices", methods=["POST"])
    @login_required
    def settings_channel_prices(key):
        return _save_flow(key, "prices")

    @app.route("/settings/channels/<key>/terms", methods=["POST"])
    @login_required
    def settings_channel_terms(key):
        """«Бренды и условия»: brands on/off, their conditions, the sections, the base of the price — one «было → станет»."""
        return _save_flow(key, "terms")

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
        return redirect("/settings/channels/%s?tab=terms" % key)
