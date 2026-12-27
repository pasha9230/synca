from __future__ import annotations

import json
import re
import sys
from datetime import timedelta
from pathlib import Path
import xml.etree.ElementTree as ET

from flask import abort, flash, jsonify, redirect, render_template, request

from .. import avito_upload, brand_history, client_terms, connections, price_push, staging, store
from ..cycle import run_for_accounts
from ..publishing import feed_lock, publish_live_accounts, remember_expected
from ..settings_store import active_settings
from ..transport import urllib_transport
from ..fetcher import wheel_snapshot_path
from ..webmim import brand_key
from ..webmim_wheels import parse_unload as parse_wheels
from .data import load_merged, load_reference
from ..settings_store import (
    PercentLimitError, StaleDraftError, cancel_draft, confirm_draft, get_active,
)
from .common import SUMS_PAGES, author, get_conn, local_today, login_required, now, now_iso, remember_page, return_page, review_or_back, safe_path, shows
from .routes_main import context

# a markup with the sale price (public) gives the purchase back (2026-12-27): the brand card and «Отменить план» are nothing but the %s
SUMS_PAGES.update({"settings_brand_card": "purchase", "settings_brand_plan_cancel": "purchase"})
PRICING_WITHOUT_PCT = ("wheel_templates", "wheel_account")      # the forms of /settings/pricing that carry no markup
from . import service


def _int_or_none(value):
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


PANEL_LOCK_WAIT = 60.0
OWN_AUDIT_LINES = 2000      # lines «было → стало» of the own prices one «Применить» keeps in the audit (a press is up to 1000 positions × accounts)


def apply_publish(app, verify=None, upload=False) -> list:
    """Rebuild every account feed from the stored supplier unload and publish the live ones on our side.
    `verify` (optional) runs inside the feed lock before anything is built: a text means «stop, with this reason».
    `upload`: after our side is published, start the Avito autoload upload for the accounts that were published (outside the lock)."""
    feed_root = app.config.get("FEED_ROOT")
    if not feed_root:
        return ["Каталог фидов не задан (TIRES_FEED_ROOT): фид не опубликован."]
    conn = get_conn()
    with feed_lock(feed_root, wait=PANEL_LOCK_WAIT, strict=False) as acquired:        # shorter than the worker timeout, so the page answers
        if not acquired:
            return ["Фид сейчас обновляется другим процессом (цикл или другая публикация): повторите через минуту."]
        if verify is not None:
            problem = verify()
            if problem:
                return [problem]
        try:
            before = price_push.snapshot(conn, feed_root)            # the prices Avito has from the feed: what changes goes through the API
        except Exception as err:                                     # noqa: BLE001 - the prices on Avito never stop a publication
            before = {}
            print("цены фида до публикации не прочитаны, на Авито через API не уйдут (%s: %s)" % (type(err).__name__, err), file=sys.stderr)
        try:
            settings = active_settings(conn)
            parsed = load_merged(conn, settings, app.config["UNLOAD_PATH"])
            if 1 in parsed.unavailable or not parsed.offers:
                raise ValueError("выгрузка первого поставщика недоступна или пуста: публикация остановлена")
            ref = load_reference(app.config["REFERENCE_PATH"])
            built = run_for_accounts(conn, None, ref, now().date(), feed_root, settings=settings, parsed=parsed,
                                     input_sha="panel", now=now() + timedelta(hours=3), wheel_path=wheel_snapshot_path(app.config["UNLOAD_PATH"]))
        except (OSError, ValueError) as err:
            return ["Фид не пересобран: %s" % err]
        failed = {r.account_id for r in built if not r.ok}
        lines = [
            "%s: в фиде не осталось ни одного объявления, пустой фид не публикуется" % r.name if "feed is empty" in r.error
            else "%s: фид не собран (%s)" % (r.name, r.error)
            for r in built if not r.ok]
        published = []
        for res in publish_live_accounts(conn, feed_root, skip_ids=failed):
            if res["ok"]:
                published.append(res)
            if res.get("skipped") and not res["ok"] and res["message"].startswith("фид не собран"):
                continue
            lines.append("Опубликовано: %s, %s" % (res["name"], res["message"]) if res["ok"]
                         else "Не публикуется: %s, %s" % (res["name"], res["message"]) if res.get("skipped")
                         else "%s: %s" % (res["name"], res["message"]))
        lines.extend(_queue_prices(app, conn, feed_root, before, [res["id"] for res in published]))
    if upload:
        lines.extend(_start_avito_uploads(app, conn, published))
    return lines


def _queue_prices(app, conn, feed_root, before, published_ids) -> list:
    """The ads whose price the publication changed, queued for the item API, and the sender started apart from the request."""
    if not before:
        return []
    try:
        counts = price_push.queue_changes(conn, feed_root, before, published_ids, now_iso(), author())
    except Exception as err:                                         # noqa: BLE001 - published already: only the fast price is lost
        conn.rollback()
        return ["Цены на Авито не поставлены в очередь (%s): Авито возьмёт их из фида." % type(err).__name__]
    lines = []
    sending = [a for a in counts if price_push.mode(conn, a) == "on"]
    if sending:
        kwargs = {"popen": app.config["POPEN"]} if app.config.get("POPEN") else {}
        pid = price_push.spawn(app.config["DB_PATH"], feed_root, app.config.get("SECRET_KEY_FILE") or "", **kwargs)
        total = sum(counts[a] for a in sending)
        lines.append("Цены на Авито: отправляются сразу, объявлений %d." % total if pid
                     else "Цены на Авито: в очереди %d, отправит ближайший цикл (процесс отправки не запустился)." % total)
    checked = sum(n for a, n in counts.items() if a not in sending)
    if checked:
        lines.append("Цены на Авито (проверка, ничего не отправлено): ушло бы объявлений %d — список в «Подключения → Авито»." % checked)
    return lines


def _start_avito_uploads(app, conn, published) -> list:
    if not published:
        return ["Загрузка на Авито не запущена: ни один фид не опубликован."]
    box = app.config.get("SECRET_BOX")
    if box is None:
        return ["Загрузка на Авито не запущена: мастер-ключ недоступен."]
    http = app.config.get("AVITO_HTTP") or urllib_transport
    lines = []
    for res in published:
        started, text = avito_upload.start_upload(conn, box, res["id"], http)
        lines.append("Опубликовано на Авито: %s, %s" % (res["name"], text) if started
                     else "Авито, %s: загрузка не запущена, %s" % (res["name"], text))
        store.write_audit(conn, now_iso(), author(), "avito_upload_started" if started else "avito_upload_refused",
                          {"account": res["id"], "text": text[:200]})
    return lines


def publish_now(app):
    """After a confirmed change: rebuild the feeds and publish the live accounts at once. None when there is nothing to publish to."""
    if not app.config.get("FEED_ROOT"):
        return None
    conn = get_conn()
    if not connections.list_feed_accounts(conn):
        return None
    lines = apply_publish(app)
    store.set_state(conn, "last_publish", json.dumps({"at": now_iso(), "lines": lines}, ensure_ascii=False))
    return lines


def publish_summary(lines) -> str:
    """One line for the flash after an automatic publication."""
    prices = [line for line in lines if line.startswith("Цены на Авито")]
    tail = "".join(" " + line for line in prices)
    lines = [line for line in lines if not line.startswith("Цены на Авито")]
    done = [line.replace("Опубликовано: ", "", 1) for line in lines if line.startswith("Опубликовано")]
    other = [line for line in lines if not line.startswith("Опубликовано")]
    if done and not other:
        return "Фид обновлён для Авито: " + "; ".join(done) + "." + tail
    if done:
        return "Фид обновлён для Авито: " + "; ".join(done) + ". Не обновлено: " + "; ".join(other[:3]) + "." + tail
    return "Фид для Авито не обновлён: " + "; ".join(other[:3]) + "." + tail


def _row_entries(form, prefix: str, brand: str) -> list:
    """(brand, season, small, large, publish) for the seasons of one row of the brands form (nothing for untouched ones)."""
    entries = []
    for season in service.SEASONS:
        small, large = form.get(prefix + season + "_small", "").strip(), form.get(prefix + season + "_large", "").strip()
        switch = (form.get(prefix + season + "_on") == "on") if prefix + season + "_form" in form else None
        if not small and not large and switch is None:
            continue
        if bool(small) != bool(large):
            raise ValueError("%s: заполните оба процента, до R17 и от R18." % re.sub(r"^S\d+:", "", brand))
        if small or large:
            small, large = service._float(small, "до R17"), service._float(large, "от R18")
        else:
            small = large = None
        entries.append((brand, season, small, large, switch))
    return entries


def _valid_from(form) -> str:
    """«Действует с» of the brands' forms: '' — today (as before: into the working draft); a later day — planned; an earlier one refused."""
    text = (form.get("valid_from") or "").strip()
    today = local_today().isoformat()
    if not text or text == today:
        return ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError("«Действует с»: нужна дата.")
    if text < today:
        raise ValueError("«Действует с»: дата в прошлом. Прошлое не меняется: укажите сегодня или будущую дату.")
    return text


def _ru_day(day: str) -> str:
    return "%s.%s.%s" % (day[8:10], day[5:7], day[:4]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or "") else (day or "с самого начала")


def _brand_journal(conn, brand: str) -> dict:
    """The history block of «Бренды и наценки»: the planned changes and the journal (one brand's with its start, or every change)."""
    plans = brand_history.planned(conn)
    if brand:
        plans = [p for p in plans if p["brand"] == brand]
    return {"brand_plans": plans, "brand_journal": brand_history.journal(conn, brand), "hist_brand": brand,
            "hist_label": re.sub(r"^S\d+:", "", brand), "ru_day": _ru_day, "msk_time": _msk_time,
            "hist_brands": [(b, re.sub(r"^S\d+:", "", b)) for b in brand_history.brands_in_journal(conn)]}


PCT_KEYS = ("pricing", "wheel_pricing", "price_overrides", "overrides")     # the draft's fields that hold a markup or an own price


def _review_without_pct(review: dict) -> dict:
    """«Было → станет» of a draft for who may not see the purchase (2026-12-27): a markup or an own price with the sale price (public)
    gives the purchase back, so the lines and the technical fields that print them go, one line says so; the counts and prices stay."""
    hidden = len(review["lines"]) - len(review["lines_no_pct"])
    lines = review["lines_no_pct"] + (["Наценки и свои цены: скрыто строк %d — видны только с правом «Видеть закупку»" % hidden] if hidden else [])
    risky = ["Есть своя цена ниже закупки или дальше 30 % от цены фида — подробности видны только с правом «Видеть закупку»"] \
        if review.get("own_risky") else []                 # the confirmation it asks for stays (needs_strong), said without a sum
    clients = dict(review["clients"], lines=[], out=["клиентов: %d" % len(review["clients"].get("out") or [])] if review["clients"].get("out") else [])
    return dict(review, lines=lines, own_table=None, own_risky=risky, own_audit=[], clients=clients,
                diff={k: v for k, v in review["diff"].items() if k not in PCT_KEYS})


def _msk_time(moment: str) -> str:
    """A UTC moment of the base as the owner reads it: Moscow, «04.12.2026 15:30»."""
    from datetime import datetime
    try:
        t = datetime.fromisoformat(str(moment)[:19]) + timedelta(hours=3)
    except ValueError:
        return str(moment or "")
    return t.strftime("%d.%m.%Y %H:%M")


EXCL_SEASONS = {"summer": "Лето", "winter": "Зима", "all": "Всесезонные"}     # «Сезонность» of /settings/exclusions, as the catalog's «Сезон»
EXCL_STUDS = {"studded": "Шипы", "friction": "Без шипов"}


def _radius(value):
    """A radius of the filter «R от … до …»: a whole number 1..99, anything else is no bound."""
    value = (value or "").strip().upper().lstrip("R")
    return int(value) if value.isdigit() and 0 < int(value) < 100 else None


def register(app) -> None:
    app.jinja_env.globals["plural"] = service.plural
    # the pages whose bar «Не применено: N» applies the working draft in place (the owner 2026-10-29); the other pages keep «Посмотреть и применить»
    app.jinja_env.globals["SETTINGS_BAR_PAGES"] = ("settings_page", "settings_brands_page", "settings_brand_card", "settings_exclusions_page",
                                                   "economics_terms", "economics_avito_costs", "catalog")      # the catalog: its brands go off and on the feed there too

    @app.route("/brands")
    @login_required
    def brands():
        return redirect("/catalog" + ("?" + request.query_string.decode() if request.query_string else ""))

    def _suppliers_ex(conn, season=None, studs=None, r_from=None, r_to=None):
        return [{"supplier": sp, "ex": service.exclusions(conn, sp["id"], app.config["UNLOAD_PATH"], season, studs, r_from, r_to)}
                for sp in connections.list_suppliers(conn)]

    @app.route("/settings")
    @login_required
    def settings_page():
        conn = get_conn()
        suppliers_ex = _suppliers_ex(conn)
        point_names = {}
        for account in connections.list_feed_accounts(conn):
            for row in connections.list_addresses(conn, account["id"]):
                if row["name"]:
                    point_names.setdefault(str(row["address_id"]), row["name"])
        raw = staging.effective_raw(conn)                       # the pending changes shown as they will be after «Применить»
        pack4_rules = [{"rule": r, "text": service.pack4_rule_text(r)} for r in service.pack4_rules_of(raw)]
        multi = len(suppliers_ex) > 1
        pack4_brands = [{"value": ("S%d:" % sp["supplier"]["id"] if sp["supplier"]["id"] != 1 else "") + x,
                         "label": x + (" · %s" % sp["supplier"]["name"] if multi else "")}
                        for sp in suppliers_ex for x in sp["ex"]["brand_all"]]
        pack4_brands.sort(key=lambda b: b["label"])
        pack4_diameters = sorted({d for sp in suppliers_ex for d in sp["ex"]["diameter_choices"]})
        return render_template("settings.html", raw=raw, point_names=point_names,
                               pack4_rules=pack4_rules, pack4_brands=pack4_brands, pack4_diameters=pack4_diameters)

    def _wheel_brands(conn):
        path = wheel_snapshot_path(Path(app.config["UNLOAD_PATH"]))
        territory = connections.supplier_territory(conn, 1, active_settings(conn))
        try:
            data = parse_wheels(path.read_bytes(), territory)
        except (OSError, ET.ParseError):
            return None
        result = {}
        for wheel in data.offers.values():
            key = brand_key(wheel.brand)
            if key:
                result.setdefault(key, {"label": wheel.brand, "count": 0})["count"] += 1
        return result

    def _brand_accounts(conn):
        """{brand key: «только: …»} for a brand some account does not carry (its tab «Бренды», account_brands.py)."""
        from .. import account_brands
        accounts = connections.list_feed_accounts(conn)
        return account_brands.accounts_note(conn, accounts, {a["id"]: connections.display_name(conn, a["id"]) for a in accounts})

    @app.route("/settings/brands")
    @app.route("/settings/brands/card")
    @login_required
    def settings_brands_old():
        """«Бренды и наценки» are «Каналы продаж → Общие настройки» since 2026-12-08 (the owner): the old addresses lead there."""
        target = "/settings/channels/general" + ("/card" if request.path.endswith("/card") else "")
        query = request.query_string.decode("utf-8", "replace")
        return redirect(target + ("?" + query if query else ""))

    @app.route("/settings/channels/general")
    @login_required
    def settings_brands_page():
        from .. import categories, channels, wheel_templates
        conn = get_conn()
        pct = shows("purchase")                             # without «Видеть закупку» no markup: tables, wheels %, their history
        wheel_brands = _wheel_brands(conn)
        wheel_settings = staging.effective_raw(conn)
        wheel_rules = wheel_settings.get("wheel_pricing", {})
        if wheel_rules:                                     # a brand set before and gone from the unload now: still shown, its rule kept
            wheel_brands = dict(wheel_brands or {})
            for key in wheel_rules:
                wheel_brands.setdefault(key, {"label": key, "count": 0})
        wheel_accounts = [{"id": a["id"], "name": connections.display_name(conn, a["id"]),
                           "addresses": connections.list_addresses(conn, a["id"]),
                           "selected": wheel_settings.get("wheel_accounts", {}).get(str(a["id"]), []),
                           "on": categories.wheels_on(conn, a["id"]), "key": channels.avito(a["id"]).replace(":", "-")}
                          for a in connections.list_feed_accounts(conn)]     # every account (2026-12-24); «Диски» is switched per channel
        return render_template("settings_brands.html", wheel_brands=wheel_brands, wheel_rules=wheel_rules if pct else {}, wheel_accounts=wheel_accounts, wheel_rev=staging.rev(staging.summary(conn)["changes"]),
                               wheel_templates=wheel_settings.get("wheel_templates") or {}, wheel_template_help=wheel_templates.PLACEHOLDERS,
                               wheel_default_title=wheel_templates.DEFAULT_TITLE, wheel_default_description=wheel_templates.DEFAULT_DESCRIPTION,
                               raw=get_active(conn)[1], today=local_today().isoformat(), **(_brand_journal(conn, request.args.get("hist", "")) if pct else {}),
                               brand_accounts=_brand_accounts(conn), shows_pct=pct,
                               pricing_tables=[] if not pct else [
            {"supplier": sp, "rows": service.pricing_table(conn, sp["id"], app.config["UNLOAD_PATH"], load_reference(app.config["REFERENCE_PATH"])),
             "stale": service.supplier_stale_text(conn, sp["id"], app.config["UNLOAD_PATH"]),
             "tochki_off": service.tochki_off_state(conn, sp["id"], app.config["UNLOAD_PATH"])}
            for sp in connections.list_suppliers(conn)])

    @app.route("/settings/channels/general/card")
    @login_required
    def settings_brand_card():
        conn = get_conn()
        try:
            supplier_id = int(request.args.get("supplier", "1"))
        except ValueError:
            abort(404)
        supplier = connections.get_supplier(conn, supplier_id)
        if supplier is None:
            abort(404)
        rows = service.pricing_table(conn, supplier_id, app.config["UNLOAD_PATH"], load_reference(app.config["REFERENCE_PATH"]))
        row = next((r for r in rows if r["brand"] == request.args.get("brand", "")), None)
        if row is None:
            abort(404)
        return render_template("settings_brand_card.html", raw=get_active(conn)[1], supplier=supplier, row=row,
                               today=local_today().isoformat(), **_brand_journal(conn, row["brand"]),
                               card_url=request.full_path.rstrip("?"), stale=service.supplier_stale_text(conn, supplier_id, app.config["UNLOAD_PATH"]))

    @app.route("/settings/exclusions")
    @login_required
    def settings_exclusions_page():
        conn = get_conn()
        from .routes_catalog import orphan_rules
        season = request.args.get("season") if request.args.get("season") in EXCL_SEASONS else None     # the catalog's values (Season)
        studs = request.args.get("studs") if request.args.get("studs") in EXCL_STUDS else None
        r_from, r_to = (_radius(request.args.get(k)) for k in ("r_from", "r_to"))
        if r_from is not None and r_to is not None and r_from > r_to:          # «от» above «до»: swapped (the owner 2026-12-14)
            r_from, r_to = r_to, r_from
        shown = _suppliers_ex(conn, season, studs, r_from, r_to)
        radii = sorted({d for sp in shown for d in sp["ex"]["diameter_choices"]})   # the radii the suppliers really have (not narrowed)
        return render_template("settings_exclusions.html", raw=get_active(conn)[1], suppliers_ex=shown,
                               orphans=orphan_rules(app, conn), season=season or "", studs=studs or "",
                               r_from=r_from, r_to=r_to, radii=radii,
                               excl_seasons=EXCL_SEASONS, excl_studs=EXCL_STUDS)

    @app.route("/settings/draft", methods=["POST"])
    @login_required
    def settings_draft():
        """The form «Общие» into the working draft with every other pending change (the owner 2026-10-29: changes pile up, «Применить» once)."""
        conn = get_conn()
        try:
            changes = service.changes_from_settings_form(staging.effective_raw(conn), request.form)
            if changes:
                staging.set_fields(conn, changes, now_iso(), expect=request.form.get("draft_rev", ""))
        except staging.DraftChangedError as err:
            flash(str(err))
            return redirect("/settings")
        except (ValueError, StaleDraftError) as err:
            flash("Ошибка в форме: %s" % err)
            return redirect("/settings")
        if not changes:
            flash("Изменений нет.")
            return redirect("/settings")
        return review_or_back(conn, "/settings")

    @app.route("/settings/pricing", methods=["POST"])
    @login_required
    def settings_pricing():
        conn = get_conn()
        form = request.form
        if form.get("scope") not in PRICING_WITHOUT_PCT and not shows("purchase"):
            abort(403)                                      # every other form sends a markup back (and its page shows none)
        if form.get("scope") == "wheel_templates":
            try:
                staging.set_wheel_templates(conn, form.get("title", "").strip(), form.get("description", "").replace("\r\n", "\n").strip(), now_iso(), expect=form.get("rev"))
            except (ValueError, StaleDraftError, staging.DraftChangedError) as err:
                flash(str(err), "error")
                return redirect("/settings/channels/general#templates-wheels")
            return review_or_back(conn, "/settings/channels/general#templates-wheels")
        if form.get("scope") == "wheel_account":
            try:
                account_id = int(form.get("account", ""))
                account = connections.get_account(conn, account_id)
                if account is None or not account["feed_enabled"]:
                    raise ValueError("Диски можно публиковать только на аккаунте с включённым фидом.")
                valid = {a["address_id"] for a in connections.list_addresses(conn, account_id) if a["address_id"]}
                addresses = form.getlist("address")
                if any(a not in valid for a in addresses):
                    raise ValueError("Адрес отсутствует в выбранном аккаунте.")
                staging.set_wheel_account(conn, account_id, addresses, now_iso(), expect=form.get("rev"))
            except (ValueError, StaleDraftError, staging.DraftChangedError) as err:
                flash(str(err), "error")
                return redirect("/settings/channels/general#pricing-wheels")
            return review_or_back(conn, "/settings/channels/general#pricing-wheels")
        if form.get("scope") == "wheels":                 # the whole table, one «Сохранить» (2026-12-25: a row's own button lost the rest)
            try:
                known = set(_wheel_brands(conn) or {}) | set(staging.effective_raw(conn).get("wheel_pricing") or {})
                rules = staging.effective_raw(conn).get("wheel_pricing") or {}
                wanted = {}
                for brand in dict.fromkeys(form.getlist("wkey")):
                    if brand not in known:
                        raise ValueError("Бренд отсутствует в выгрузке дисков МИМ.")
                    small, large = (form.get("%s|%s" % (k, brand), "").strip().replace(",", ".") for k in ("small", "large"))
                    enabled = form.get("enabled|" + brand) == "1"
                    if not small and not large and not enabled and brand not in rules:
                        continue                        # a brand never set and left empty: nothing to save
                    if not small or not large:
                        raise ValueError("%s: укажите наценку до R17 и от R18." % brand)
                    rule = (float(small), float(large), enabled)
                    old = rules.get(brand) or {}
                    if (old.get("pct_small"), old.get("pct_large"), bool(old.get("enabled"))) != rule:
                        wanted[brand] = rule
                if wanted:
                    staging.set_wheel_pricing_many(conn, wanted, now_iso(), expect=form.get("rev"))
            except (ValueError, StaleDraftError, staging.DraftChangedError) as err:
                flash(str(err), "error")
                return redirect("/settings/channels/general#pricing-wheels")
            if not wanted:
                flash("Изменений нет.")
                return redirect("/settings/channels/general#pricing-wheels")
            return review_or_back(conn, "/settings/channels/general#pricing-wheels")
        if form.get("scope") == "wheel":
            try:
                brands = _wheel_brands(conn)
                brand = form.get("brand", "")
                if brands is None or brand not in brands:
                    raise ValueError("Бренд отсутствует в выгрузке дисков МИМ.")
                small = float(form.get("small", "").strip().replace(",", "."))
                large = float(form.get("large", "").strip().replace(",", "."))
                staging.set_wheel_pricing(conn, brand, small, large, now_iso(), enabled=form.get("enabled") == "1", expect=form.get("rev"))
            except (ValueError, StaleDraftError, staging.DraftChangedError) as err:
                flash(str(err), "error")
                return redirect("/settings/channels/general#pricing-wheels")
            return review_or_back(conn, "/settings/channels/general#pricing-wheels")
        try:
            supplier_id = int(form.get("supplier", ""))
        except ValueError:
            abort(404)
        if connections.get_supplier(conn, supplier_id) is None:
            abort(404)
        back = "/settings/channels/general#pricing-%d" % supplier_id
        asked = safe_path(form.get("next", ""))
        if asked.startswith("/settings/channels/general/card?"):
            back = asked
        table = {row["brand"]: row for row in service.pricing_table(conn, supplier_id, app.config["UNLOAD_PATH"])}
        entries, skipped = [], 0
        try:
            if form.get("scope") == "brand":
                row = table.get(form.get("brand", ""))
                if row is None:
                    raise ValueError("У этого поставщика нет бренда «%s»." % form.get("brand", ""))
                entries = _row_entries(form, "", row["brand"])
                if not entries:
                    raise ValueError("Укажите проценты хотя бы для одного сезона.")
            elif form.get("scope") == "table":
                only = form.get("only", "")
                index = 0
                while "r%d_brand" % index in form:
                    if not only or only == str(index):
                        brand = form["r%d_brand" % index]
                        if brand not in table:
                            raise ValueError("У этого поставщика нет бренда «%s»." % brand)
                        entries += _row_entries(form, "r%d_" % index, brand)
                    index += 1
                if not entries:
                    raise ValueError("Нечего применять: отметьте сезоны или заполните проценты.")
            elif form.get("scope") == "brand_all":
                if form.get("brand", "") not in table:
                    raise ValueError("У этого поставщика нет бренда «%s»." % form.get("brand", ""))
                switch_on = form.get("enabled") == "on"
                staging.set_brand_enabled(conn, form["brand"], switch_on, now_iso())
                if not switch_on:
                    extra = service.warn_forced(conn, form["brand"], app.config["UNLOAD_PATH"])
                    if extra:
                        flash(extra)
                return review_or_back(conn, back)
            elif form.get("scope") == "bulk":
                wanted = form.get("season", "*")
                if wanted != "*" and wanted not in service.SEASONS:
                    raise ValueError("Неизвестный сезон.")
                publish = {"on": True, "off": False}.get(form.get("publish", ""))
                small_raw, large_raw = form.get("small", "").strip(), form.get("large", "").strip()
                if bool(small_raw) != bool(large_raw) or (not small_raw and publish is None):
                    raise ValueError("Заполните оба процента: до R17 и от R18.")
                if small_raw:
                    small, large = service._float(small_raw, "до R17"), service._float(large_raw, "от R18")
                else:
                    small = large = None
                for row in table.values():
                    for season in service.SEASONS:
                        sc = row["seasons"][season]
                        if wanted not in ("*", season) or not (sc["count"] or (publish is False and sc["enabled"])):
                            continue
                        if publish and small is None and sc["small"] == "":
                            skipped += 1                       # nothing to publish with: no percents yet
                            continue
                        entries.append((row["brand"], season, small, large, publish))
                if not entries:
                    raise ValueError("У этого поставщика нет подходящих позиций: проценты у них не заданы." if skipped
                                     else "У этого поставщика нет позиций выбранного сезона.")
            else:
                raise ValueError("Неизвестное действие.")
            day = _valid_from(form)
            if day:                                    # «Действует с» in the future: the % are planned, the switches go to the draft now
                shown = staging.effective_raw(conn).get("pricing")          # what the form showed: a field typed differently is planned
                brand_history.check_limit([(b, s, sm, lg) for b, s, sm, lg, _ in entries], float(get_active(conn)[1]["pct_limit"]))
                switches = [(b, s, None, None, on) for b, s, _, _, on in entries if on is not None]
                if switches:                           # «Публиковать» is not dated: it goes to the draft now
                    staging.set_brand_state(conn, switches, now_iso())
                planned = brand_history.plan(conn, [(b, s, sm, lg) for b, s, sm, lg, _ in entries if sm is not None], shown, day,
                                             local_today().isoformat(), float(get_active(conn)[1]["pct_limit"]), now_iso(), author())
                flash("Запланировано изменений: %d, действуют с %s; применятся сами в этот день." % (planned, _ru_day(day)) if planned
                      else "Проценты не изменились: планировать нечего.", "ok")
                if switches and staging.summary(conn)["count"]:
                    return review_or_back(conn, back)
                return redirect(back)
            staging.set_brand_state(conn, entries, now_iso())
            if skipped:
                flash("Пропущено сочетаний без процентов: %d." % skipped)
        except (ValueError, StaleDraftError) as err:
            flash(str(err))
            return redirect(back)
        return review_or_back(conn, back)

    @app.route("/settings/brands/plan/<int:row_id>/cancel", methods=["POST"])
    @login_required
    def settings_brand_plan_cancel(row_id):
        """«Отменить» a planned change of a brand's % (the owner 2026-12-04); the rights of «Бренды и наценки» (settings_pricing)."""
        back = safe_path(request.form.get("next", "")) or "/settings/channels/general#brand-history"
        try:
            found = brand_history.cancel(get_conn(), row_id, now_iso(), author())
        except ValueError as err:
            flash(str(err))
            return redirect(back)
        flash("План отменён: %s, %s, %s → %g %% с %s." % (found["brand_label"], found["season_name"], found["field_name"],
                                                          found["new_value"], _ru_day(found["valid_from"])), "ok")
        return redirect(back)

    @app.route("/draft/<int:draft_id>")
    @login_required
    def draft(draft_id):
        conn, settings, parsed, ref = context(app)
        try:
            review = service.draft_review(conn, draft_id, parsed, ref, now().date(), now() + timedelta(hours=3), wheel_path=wheel_snapshot_path(Path(app.config["UNLOAD_PATH"])), feed_root=app.config.get("FEED_ROOT"))
        except ValueError:
            abort(404)
        back_url = return_page("/catalog", keep=True)
        labels = (("/settings/channels/general", "Каналы продаж → Общие настройки"), ("/settings/exclusions", "Исключения"), ("/settings", "Остатки и публикация фида"),
                  ("/mappings", "Сопоставления"))
        back_label = next((label for prefix, label in labels if back_url.startswith(prefix)), "Каталог")
        if not shows("purchase"):
            review = _review_without_pct(review)
        return render_template("draft.html", r=review, back_url=back_url, back_label=back_label)

    @app.route("/draft/<int:draft_id>/confirm", methods=["POST"])
    @login_required
    def draft_confirm(draft_id):
        """«Применить» of the page /draft/N, or of the bar of a settings page (`next`: the page, where it comes back after the publication;
        every check stays, a missing confirmation sends to /draft/N as before, and from there back to the page)."""
        strong = request.form.get("strong") == "on"
        stay = safe_path(request.form.get("next", ""))
        conn, settings, parsed, ref = context(app)
        try:
            review = service.draft_review(conn, draft_id, parsed, ref, now().date(), now() + timedelta(hours=3), wheel_path=wheel_snapshot_path(Path(app.config["UNLOAD_PATH"])), feed_root=app.config.get("FEED_ROOT"))
        except ValueError:
            abort(404)

        def again(text):
            flash(text)
            if stay:
                remember_page(stay)
            return redirect("/draft/%d" % draft_id)
        if request.form.get("rev") != review["rev"]:
            return again("Черновик изменился после просмотра: проверьте итог ещё раз и подтвердите заново.")
        agreed = request.form.get("agreed_gone", "")
        if review["guard"]["over"] and agreed and agreed != str(review["guard"]["gone"]):    # the bar's tick was for another number
            return again("Число снимаемых объявлений изменилось: исчезнет %d. Проверьте и подтвердите заново." % review["guard"]["gone"])
        if review["guard"]["over"] and request.form.get("understand") != "on":
            return again("Подтвердите снятие: исчезнет %d объявлений, это больше порога защиты (%d). Отметьте «Я понимаю»." % (
                review["guard"]["gone"], review["guard"]["limit"]))
        if review["own_risky"] and not strong:                 # a fixed own price far from the feed's or below the purchase: asked once more
            return again("Своя цена ниже закупки или сильно отличается от цены фида: отметьте «Подтверждаю значения вне диапазона».")
        try:
            confirm_draft(get_conn(), draft_id, now_iso(), author(), strong=strong)
        except StaleDraftError:
            return again("Черновик устарел: настройки уже изменены. Создайте новый.")
        except PercentLimitError as err:
            return again("Процент %s вне допустимого диапазона: нужно усиленное подтверждение." % err.max_pct)
        except client_terms.FollowError as err:                # a client's % would leave −50…300: the list stays on the draft
            return again(str(err))
        except ValueError as err:
            flash(str(err))
            return redirect(stay or return_page())
        if review["own_audit"]:                               # the own prices applied, «было → стало» (the owner 2026-11-03)
            store.write_audit(get_conn(), now_iso(), author(), "own_price_confirmed",
                              {"draft": draft_id, "lines": review["own_audit"][:OWN_AUDIT_LINES],
                               "more": max(0, len(review["own_audit"]) - OWN_AUDIT_LINES)})
        if review["guard"]["gone"]:
            remember_expected(get_conn(), active_settings(get_conn()).version, review["guard"]["gone_ads"])
        lines = publish_now(app)                               # a confirmed change always goes to the feed Avito reads
        if stay:
            return_page()                                      # forget the page the draft was opened from: we are back on it
            flash("Настройки применены. " + (publish_summary(lines) if lines is not None else ""), "ok")
            return redirect(stay)
        flash("Настройки применены.")
        if lines is not None:
            return redirect("/publish/result")
        return redirect(return_page())

    @app.route("/settings/pending")
    @login_required
    def settings_pending():
        """What «Применить» of the bar of a settings page changes in the feed, for the bar (asked by its script: the count takes a while)."""
        conn = get_conn()
        staged = staging.summary(conn)
        if staged["draft_id"] is None or staged["stale"]:
            return jsonify(open=False, count=0)
        _, settings, parsed, ref = context(app)
        review = service.draft_review(conn, staged["draft_id"], parsed, ref, now().date(), now() + timedelta(hours=3), wheel_path=wheel_snapshot_path(Path(app.config["UNLOAD_PATH"])), feed_root=app.config.get("FEED_ROOT"))
        return jsonify(open=True, draft=staged["draft_id"], rev=review["rev"], line=service.pending_line(review),
                       count=staging.count_of(get_active(conn)[1], review["draft"]["changes"]),
                       guard={"over": review["guard"]["over"], "gone": review["guard"]["gone"], "limit": review["guard"]["limit"]},
                       strong=bool(review["needs_strong"]))

    @app.route("/publish/result")
    @login_required
    def publish_result():
        return render_template("publish_result.html", last=service.last_publish(get_conn()), back=return_page("/catalog", keep=True))

    @app.route("/draft/<int:draft_id>/cancel", methods=["POST"])
    @login_required
    def draft_cancel(draft_id):
        try:
            cancel_draft(get_conn(), draft_id, now_iso(), author())
            flash("Черновик отменён.")
        except ValueError as err:
            flash(str(err))
        return redirect(return_page())
