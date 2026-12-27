"""«Аналитика рекламы» (the owner 2026-11-11, stage 1: read only): the spending on Avito per ad of the feed accounts against its sales, the
ДРР and the prices of a view. The section «analytics» with the money right (the owner and the partner); the figures are those of ads_spend.
2026-11-12, «как в Roistat»: the tree of groups of ads_tree (the levels `g`, the sort `s` and `d`, the filter `f`, the period `p` are in the
address; the levels and «Колонки» are kept for the person)."""
from __future__ import annotations

from urllib.parse import urlencode
from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request

from .. import ads_spend, ads_tree, users, user_prefs
from .common import current_user, get_conn, local_today, login_required, now_iso, safe_path, shows

PERIOD_NAMES = {7: "7 дней", 30: "30 дней", 90: "90 дней"}
FILTER_NAMES = {"": "Все объявления", "sales": "Только с продажами", "spend": "Только с расходами"}
GROUPINGS = {"account": ("Аккаунт", ("account", "brand", "ad")), "brand": ("Бренд", ("brand", "ad")), "ad": ("Объявление", ("ad",))}
FILTERS_PREF = "ads.filters"        # 2026-12-07: «Показать», the account and the brand of «Фильтры», kept for the person
REASON_NAMES = {ads_spend.NO_CHAT: "у заказа нет чата Авито и звонка", ads_spend.NO_ITEM: "в чате заказа нет объявления",
                ads_spend.NO_FEED: "чат или звонок аккаунта без фида", ads_spend.CALL_NO_ITEM: "звонок без объявления, аккаунт без фида",
                ads_spend.MANUAL: "продажа вручную"}
PATH = "/economics/ads"
PROFIT_COLUMNS = ("margin", "profit", "romi")        # with «Видеть прибыль» off: neither the columns nor a sort by them


def address(p: int, g, s: str, d: str, f: str, start: str = "", end: str = "", a=None, b: str = "", q: str = "") -> str:
    """The address of the page with this choice: the default sort (by the spending, the most first) is spelled too, «d=asc» only when up."""
    query = [("p", p), ("g", ",".join(g)), ("s", s)] + ([("d", "asc")] if d == "asc" else []) + ([("f", f)] if f else [])
    if start and end:
        query += [("start", start), ("end", end)]
    query += ([("a", a)] if a else []) + ([("b", b)] if b else []) + ([("q", q)] if q else [])
    return PATH + "?" + urlencode(query, safe=",")


def register(app) -> None:
    def _ads_data(conn, login, save: bool = True):
        """The page's reading of the address (the period, the grouping, the filters) and its data; `save` False («Выгрузить»): nothing
        of the person's choice is written."""
        try:
            days = int(request.args.get("p", ""))
        except ValueError:
            days = 30
        days = days if days in ads_spend.PERIODS else 30
        today = local_today()
        start_raw, end_raw = request.args.get("start", ""), request.args.get("end", "")
        explicit = bool(start_raw or end_raw)
        saved = None
        if not explicit and "p" not in request.args:
            saved = user_prefs.get(conn, login, "ads.period")
            if isinstance(saved, dict):
                start_raw, end_raw = saved.get("start", ""), saved.get("end", "")
        valid_range = False
        try:
            start, end = date.fromisoformat(start_raw), date.fromisoformat(end_raw)
            if start > end or end > today or (end - start).days >= ads_spend.KEEP_DAYS or start.toordinal() <= (end - start).days + 1:
                raise ValueError("invalid range")
            days = (end - start).days + 1
            valid_range = True
        except (ValueError, TypeError):
            if explicit:
                abort(400, "Проверьте даты: начало не позже конца, окончание не позднее сегодня, период не более 400 дней.")
            end = today - timedelta(days=1)
            start = end - timedelta(days=days - 1)
        start_raw, end_raw = start.isoformat(), end.isoformat()
        if ((explicit and valid_range) or (not explicit and "p" in request.args)) and user_prefs.get(conn, login, "ads.period") != {"start": start_raw, "end": end_raw}:
            if save:
                user_prefs.put(conn, login, "ads.period", {"start": start_raw, "end": end_raw}, now_iso())
        asked = request.args.getlist("l") and ",".join(request.args.getlist("l")) or request.args.get("g", "")
        levels = ads_tree.parse_levels(asked)
        if levels:
            if save:
                ads_tree.save_levels(conn, login, levels, now_iso())
        else:
            levels = ads_tree.saved_levels(conn, login)
        sort = request.args.get("s", "")
        if sort in PROFIT_COLUMNS and not shows("profit"):
            sort = ""
        desc = request.args.get("d", "") != "asc"
        if any(k in request.args for k in ("f", "a", "b", "flt")):           # «Фильтры» chosen: kept for the next visit
            chosen = {"f": request.args.get("f", ""), "a": request.args.get("a", ""), "b": request.args.get("b", "")}
            if save and user_prefs.get(conn, login, FILTERS_PREF) != chosen:
                user_prefs.put(conn, login, FILTERS_PREF, chosen, now_iso())
        else:
            chosen = user_prefs.get(conn, login, FILTERS_PREF)
            chosen = chosen if isinstance(chosen, dict) else {}
        only = str(chosen.get("f") or "")
        try:
            acc = int(chosen.get("a") or 0) or None
        except (TypeError, ValueError):
            acc = None
        query = request.args.get("q", "")[:100]
        data = ads_tree.build(conn, end + timedelta(days=1), days, levels, sort, desc, only, custom=True, reference_today=today,
                              query=query, account=acc, brand=str(chosen.get("b") or ""))
        return data, explicit, saved, start_raw, end_raw

    def _xport(state):
        """The windows «Выгрузить» of the page: the period, the grouping and the filters of the page go along."""
        from .. import ads_export
        from . import export_view
        pairs = [(k, v) for k, v in state.items() if v and k != "g"] + [("l", lv) for lv in state.get("g") or []]
        return {key: export_view.window(spec, PATH + "/export", pairs + [("tb", key)]) for key, (spec, _rows) in ads_export.SPECS.items()}

    @app.route(PATH + "/export")
    @login_required
    def ads_analytics_export():
        """«Выгрузить» (export_any, the owner 2026-12-10): the table (`tb` table), or the table under a chart (days / brands)."""
        from .. import ads_export
        from . import export_view
        key = request.args.get("tb", "table")
        if key not in ads_export.SPECS:
            abort(404)
        data = _ads_data(get_conn(), current_user()["login"], save=False)[0]
        spec, rows = ads_export.SPECS[key]
        try:
            return export_view.send(spec, lambda fields: rows(data))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(PATH)

    @app.route(PATH)
    @login_required
    def ads_analytics_page():
        conn, login = get_conn(), current_user()["login"]
        data, explicit, saved, start_raw, end_raw = _ads_data(conn, login)
        hidden = set(ads_tree.hidden_columns(conn, login))
        profit = shows("profit")
        columns = [c for c in ads_tree.COLUMNS if profit or c[0] not in PROFIT_COLUMNS]
        shown = [c for c in columns if c[0] not in hidden and c[0] in data["filled"] | {"spend"}]
        state = {"p": data["days"], "g": data["levels"], "s": data["sort"], "d": "" if data["desc"] else "asc", "f": data["only"], "start": start_raw if explicit or saved else "", "end": end_raw if explicit or saved else "",
                 "a": data["account"] or "", "b": data["brand"], "q": data["query"]}

        def url(**changes):
            return address(**dict(state, **changes))

        grouping = next((k for k, (_, lv) in GROUPINGS.items() if tuple(data["levels"]) == lv), "")
        return render_template("ads_analytics.html", data=data, periods=PERIOD_NAMES, filters=FILTER_NAMES, reasons=REASON_NAMES,
                               levels=ads_tree.LEVELS, columns=columns, shown=shown, hidden=hidden, url=url,
                               here=url(), no_data=ads_tree.NO_DATA, today=local_today().isoformat(), groupings=GROUPINGS, grouping=grouping,
                               good_up=ads_tree.GOOD_UP, chart={"series": data["series"], "brands": [
                                   dict({"name": b["name"], "spend": b["m"]["spend"], "pieces": b["m"]["pieces"]},
                                        **({"profit": b["m"]["profit"]} if profit else {}))
                                   for b in data["brands"]]},
                               xport=_xport(state))

    @app.route(PATH + "/columns", methods=["POST"])
    @login_required
    def ads_analytics_columns():
        """«Колонки»: the columns shown, kept for the person; back to the page with the same choice."""
        perms = current_user()["perms"]
        if users.level(perms, "analytics") < users.VIEW or not users.has_right(perms, "money"):     # one's own setting of a page one sees
            abort(403)
        conn, login, show = get_conn(), current_user()["login"], request.form.getlist("show")
        if not shows("profit"):                                     # not offered in the form: the choice of before stays
            show = [k for k in show if k not in PROFIT_COLUMNS] + [k for k in PROFIT_COLUMNS if k not in ads_tree.hidden_columns(conn, login)]
        ads_tree.save_columns(conn, login, show, now_iso())
        back = safe_path(request.form.get("back", ""))
        return redirect(back if back.startswith(PATH) else PATH)
