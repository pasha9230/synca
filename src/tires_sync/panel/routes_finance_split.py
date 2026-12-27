"""«Финансы → Раздел прибыли» (the owner 2026-11-30; finance_split.py): the count of a period, «Закрыть период» with the act (.xlsx), the
settings (channels, participants, the shares of a channel by «Действует с», articles), the corrections and the import of a period the owner checked. The owner and the
partner only, as the rest of «Финансы» (routes_finance): the pages in «analytics», the posts in «orders» with the money right, every
view checks the role itself. The file of an import is read in the request and never kept: what it holds rides back in a hidden field."""
from __future__ import annotations

import json

from flask import Response, abort, flash, redirect, render_template, request

from .. import finance, finance_split as fs, form_once
from .common import SUMS_PAGES, author, get_conn, login_required, once_answer, shows
from .routes_finance import _names, _period, _staff, _who
from .routes_finance_file import BODY_MAX
from .routes_orders import local_iso

PAGE = "/finance/split"


def _back(start: str = "", end: str = "") -> str:
    start = start or request.form.get("from", "")
    end = end or request.form.get("to", "")
    return PAGE + ("?from=%s&to=%s" % (start, end) if start and end else "")


def _fail(err) -> Response:
    get_conn().rollback()
    flash(str(err))
    return redirect(_back())


def _late(conn, back: str, period_id=None) -> dict:
    """What _points_late.html shows: the accruals of the points changed after a closing (fs.points_late)."""
    return {"late": fs.points_late(conn, period_id), "late_back": back,
            "late_today_closed": finance.closed_period(conn, local_iso()[:10]) is not None}


def _seen_event(event: dict) -> dict:
    """A record of the journal for who may not see the profit: «Период … закрыт» without who gets how much."""
    if event["action"] != "close" or shows("profit"):
        return event
    return dict(event, text=event["text"].partition(" закрыт: ")[0] + " закрыт")


# nothing but the split of the profit: the act, the closing with its reconcile by the net profit
SUMS_PAGES.update({"finance_close_page": "profit", "finance_close_do": "profit", "finance_split_act": "profit"})


def _repeats_open(conn) -> int:
    from .. import import_link
    try:
        return len(import_link.links(conn)["open"])
    except Exception:                    # noqa: BLE001 - the page opens whatever the tie says
        return 0


def register(app) -> None:
    @app.route(PAGE)
    @login_required
    def finance_split_page():
        _who()
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        same = next((p for p in fs.periods(conn) if p["start"] == start and p["end"] == end), None)
        if same:                         # the very days of a closed period: the count as it was closed (the review 2026-12-26: a count
            return redirect(PAGE + "/period/%d" % same["id"])      # anew differs in «на руках», the drivers' refund, today's rules)
        result, error = None, ""
        try:
            result = fs.compute(conn, start, end)
        except finance.FinanceError as err:
            error = str(err)
        closed = next((p for p in fs.periods(conn) if p["start"] == start and p["end"] == end), None)
        return render_template("finance_split.html", tab="split", start=start, end=end, today=today, result=result, error=error,
                               closed=closed, data=fs.settings(conn), periods=fs.periods(conn), imports=fs.imports(conn),
                               adjusts=sorted(fs.list_adjusts(conn, start, end) + fs.list_points_late(conn, start, end),
                                              key=lambda a: (a["day"], a["id"])), names=_names(conn), roles=fs.ROLES, split_label=fs.split_label,
                               events=[_seen_event(e) for e in finance.list_events(conn) if e["kind"] in ("split", "import", "advance")][:40],
                               repeats_open=_repeats_open(conn), **_late(conn, "split"))

    @app.route(PAGE + "/settings")
    @login_required
    def finance_split_settings():
        _who()
        conn = get_conn()
        from .. import connections, orders
        data = fs.settings(conn)
        known = {fs._norm(x) for c in data["channels"] for x in [c["label"]] + c["aliases"]}
        free = sorted({label for label in (connections.get_sheet_label(conn, a["id"]) for a in connections.list_accounts(conn))
                       if label and fs._norm(label) not in known})
        return render_template("finance_split_settings.html", tab="split", data=data, roles=fs.ROLES, kinds=fs.KINDS, sources=orders.SOURCES,
                               staff=_staff(conn, every=True), articles=finance.articles(conn), rule_names=fs.RULE_NAMES, free=free,
                               last_closed=fs._last_closed_end(conn))

    @app.route(PAGE + "/settings", methods=["POST"])
    @login_required
    def finance_split_settings_save():
        _who()
        conn = get_conn()
        form = request.form
        part = form.get("part", "")
        now = local_iso()
        try:
            if part == "members":
                rows = []
                for i, (mid, name, role) in enumerate(zip(form.getlist("m_id"), form.getlist("m_name"), form.getlist("m_role"))):
                    rows.append({"id": int(mid) if mid.isdigit() else None, "name": name, "role": role,
                                 "logins": form.getlist("m_logins_%d" % i), "active": not form.get("m_off_%d" % i)})
                fs.save_members(conn, rows, now, author())
            elif part == "member_add":
                fs.add_member(conn, form.get("name"), form.get("role"), now, author())
            elif part == "channels":
                rows = [{"id": cid, "label": label, "aliases": aliases, "source": source, "hidden": bool(form.get("c_hidden_%s" % cid))}
                        for cid, label, aliases, source in zip(form.getlist("c_id"), form.getlist("c_label"), form.getlist("c_aliases"),
                                                               form.getlist("c_source"))]
                fs.save_channels(conn, rows, now, author())
            elif part == "channel_add":
                fs.add_channel(conn, form.get("label"), form.get("kind"), now, author())
            elif part == "share":
                shares = {k[len("share_"):]: v for k, v in form.items() if k.startswith("share_")}
                fs.save_share_version(conn, form.get("channel_id"), form.get("valid_from"), shares, now, author())
            elif part == "share_delete":
                version_id = form.get("version_id", "")
                fs.delete_share_version(conn, int(version_id) if version_id.isdigit() else 0, now, author())
            elif part == "rules":
                fs.save_rules(conn, list(zip(form.getlist("r_article"), form.getlist("r_account"))), now, author())
            else:
                abort(400)
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(PAGE + "/settings")
        flash("Настройки раздела сохранены (видно в журнале).")
        return redirect(PAGE + "/settings")

    @app.route(PAGE + "/close", methods=["POST"])
    @login_required
    def finance_split_close():
        """The old «Закрыть» (2026-12-25, the coordinator for the owner: no way round the checks, a closing has no undo): nothing is
        closed here — the same period opens in «Закрыть период» (finance_close_do closes after its checks only)."""
        _who()
        from urllib.parse import urlencode
        flash("Закрыть период можно только по шагам: проверьте шаги и нажмите «Закрыть период» внизу.")
        return redirect("/finance/close?" + urlencode({"from": request.form.get("from", ""), "to": request.form.get("to", "")}))

    # «Закрыть период по шагам» (close_wizard, the owner 2026-12-24): the same rights as the page and «Закрыть» of «Раздел прибыли»
    @app.route("/finance/close")
    @login_required
    def finance_close_page():
        _who()
        from .. import close_wizard
        conn = get_conn()
        today = local_iso()[:10]
        start, end = _period(request.args, today)
        mine = request.args.get("mine", "").strip()[:40]
        found = close_wizard.check(conn, start, end, mine, today)
        done = fs.get_period(conn, int(request.args["closed"])) if request.args.get("closed", "").isdigit() else None
        return render_template("finance_close.html", tab="split", w=found, mine=mine, today=today, done=done, **_late(conn, "close"))

    @app.route("/finance/close", methods=["POST"])
    @login_required
    def finance_close_do():
        _who()
        from .. import close_wizard
        conn = get_conn()
        form = request.form
        start, end, mine = form.get("from", ""), form.get("to", ""), form.get("mine", "").strip()[:40]
        from urllib.parse import urlencode
        back = "/finance/close?" + urlencode({"from": start, "to": end, "mine": mine})
        try:
            with finance.write_lock(conn):             # what the steps checked is what is closed: nothing is written in between
                found = close_wizard.check(conn, start, end, mine, local_iso()[:10])   # every step again: the page may be old, the form hand-made
                if found["closed"]:
                    flash("Этот период уже закрыт: второй раз закрывать не нужно.")
                    return redirect(back)
                if not found["ready"]:
                    flash("Период не закрыт: не все шаги выполнены. " + " ".join(s["text"] for s in found["steps"] if not s["ok"]))
                    return redirect(back)
                period_id = fs.close_period(conn, found["start"], found["end"], local_iso(), author(), counted=found["result"])
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(back)
        flash("Период закрыт. Ниже — что сделать дальше.")
        return redirect("/finance/close?from=%s&to=%s&closed=%d" % (found["start"], found["end"], period_id))

    @app.route(PAGE + "/period/<int:period_id>")
    @login_required
    def finance_split_period(period_id):
        _who()
        conn = get_conn()
        period = fs.get_period(conn, period_id)
        if period is None:
            abort(404)
        done = [dict(a, can_undo=finance.closed_period(conn, a["day"]) is None) for a in fs.list_points_late(conn, period_id=period_id)]
        return render_template("finance_split.html", tab="split", start=period["start"], end=period["end"], today=local_iso()[:10],
                               result=period["result"], error="", closed=period, snapshot=True, data=fs.settings(conn),
                               periods=fs.periods(conn), imports=fs.imports(conn), adjusts=[], names=_names(conn), roles=fs.ROLES,
                               split_label=fs.split_label, events=[], late_done=done, **_late(conn, "period", period_id))

    @app.route(PAGE + "/period/<int:period_id>/points-late", methods=["POST"])
    @login_required
    def finance_split_points_late(period_id):
        """«Учесть в следующем периоде» (the owner 2026-12-26): one correction of today for what the points were accrued after the closing;
        the sum is counted again on the server, a second press writes nothing (fs.count_points_late)."""
        _who()
        from urllib.parse import urlencode
        form = request.form
        back = {"period": PAGE + "/period/%d" % period_id,
                "close": "/finance/close?" + urlencode({k: form.get(k, "")[:40] for k in ("from", "to", "mine")})}.get(form.get("back"))
        if back is None:
            back = PAGE + ("?" + urlencode({k: form[k][:10] for k in ("from", "to")}) if form.get("from") and form.get("to") else "")
        try:
            got = fs.count_points_late(get_conn(), period_id, form.get("amount", ""), local_iso(), author())
        except finance.FinanceError as err:
            flash(str(err))
            return redirect(back)
        flash("Учтено: корректировка %s от %s. Закрытый расчёт не изменился; отменить можно на странице закрытого периода." % (
            fs._signed(got["amount"]), finance._ru_day(got["day"])))
        return redirect(back)

    @app.route(PAGE + "/period/<int:period_id>/act.xlsx")
    @login_required
    def finance_split_act(period_id):
        _who()
        period = fs.get_period(get_conn(), period_id)
        if period is None:
            abort(404)
        result = dict(period["result"], closed_at=period["closed_at"], closed_by=_names(get_conn())(period["closed_by"]))
        data = fs.act_xlsx(result)
        name = "razdel-pribyli_%s_%s.xlsx" % (period["start"], period["end"])
        return Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename=%s" % name})

    @app.route(PAGE + "/adjust", methods=["POST"])
    @login_required
    def finance_split_adjust():
        _who()
        conn = get_conn()
        form = request.form
        try:
            form_once.take(conn, form_once.of(form), local_iso())
            fs.add_adjust(conn, form.get("day"), form.get("account"), form.get("amount"), form.get("reason"), form.get("period_id"),
                          local_iso(), author())
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(_back())
        except finance.FinanceError as err:
            return _fail(err)
        flash("Корректировка записана (видна в журнале).")
        return redirect(_back())

    @app.route(PAGE + "/adjust/<int:row_id>/delete", methods=["POST"])
    @login_required
    def finance_split_adjust_delete(row_id):
        _who()
        conn = get_conn()
        try:
            fs.delete_adjust(conn, row_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            return _fail(err)
        flash("Корректировка удалена (видна в журнале).")
        return redirect(_back())

    @app.route(PAGE + "/import", methods=["POST"])
    @login_required
    def finance_split_import():
        _who()
        conn = get_conn()
        upload = request.files.get("file")
        data = upload.read(BODY_MAX + 1) if upload else b""
        if not data:
            flash("Выберите файл .xlsx с листами «Данные» и «Расходы».")
            return redirect(PAGE)
        try:
            parsed = fs.read_checked(data)
        except finance.FinanceError as err:
            flash(str(err))
            return redirect(PAGE)
        return render_template("finance_split_import.html", tab="split", parsed=parsed, plan=fs.import_plan(conn, parsed),
                               data=fs.settings(conn), payload=json.dumps(parsed, ensure_ascii=False))

    @app.route(PAGE + "/import/apply", methods=["POST"])
    @login_required
    def finance_split_import_apply():
        _who()
        conn = get_conn()
        form = request.form
        try:
            parsed = fs.clean_parsed(json.loads(form.get("payload", "")))
        except (ValueError, finance.FinanceError):
            flash("Данные файла повреждены: загрузите файл заново.")
            return redirect(PAGE)

        def member(value):
            return int(value) if str(value or "").isdigit() else None
        try:
            mapping = {"accounts": {label: form.get("acc_%d" % i, "") for i, label in enumerate(sorted({r["account"] for r in parsed["rows"]}))},
                       "whose": {w: form.get("whose_%d" % i, "") for i, w in enumerate(sorted({e["whose"] for e in parsed["expenses"] if e["whose"]}))},
                       "payers": {p: member(form.get("payer_%d" % i)) for i, p in enumerate(parsed.get("payers") or [])},
                       "hand": {}, "advance": None}
            for i, name in enumerate(sorted(parsed.get("hand") or {})):
                amount = fs._num(form.get("hand_amount_%d" % i))
                who = member(form.get("hand_member_%d" % i))
                if amount:
                    if who is None:
                        raise fs.SplitError("«На руках» %s: выберите участника." % name)
                    mapping["hand"][who] = mapping["hand"].get(who, 0.0) + round(amount, 2)
            if form.get("adv_amount", "").strip():
                mapping["advance"] = {"giver": form.get("adv_giver"), "holder": form.get("adv_holder"), "amount": form.get("adv_amount")}
            form_once.take(conn, form_once.of(form), local_iso())
            batch = fs.apply_import(conn, parsed, mapping, form.get("from"), form.get("to"), local_iso(), author())
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(PAGE)
        except (finance.FinanceError, KeyError, TypeError) as err:
            conn.rollback()
            flash(str(err) if isinstance(err, finance.FinanceError) else "Данные файла повреждены: загрузите файл заново.")
            return redirect(PAGE)
        b = fs.get_import(conn, batch)
        flash("Проверенный период загружен. В заказы и в Google-таблицу ничего не записано; данные панели не изменены.")
        return redirect("%s/import/%d" % (PAGE, b["id"]))

    @app.route(PAGE + "/import/<int:batch_id>")
    @login_required
    def finance_split_import_open(batch_id):
        _who()
        conn = get_conn()
        try:
            batch = fs.get_import(conn, batch_id)
        except finance.FinanceError:
            abort(404)
        return render_template("finance_split_import.html", tab="split", batch=batch, rows=fs.verified_rows(conn, batch_id),
                               data=fs.settings(conn), names=_names(conn))

    # «Повтор импорта» (import_link, the owner 2026-12-24): the page for the owner and the partner, a choice by the owner only (money)
    @app.route(PAGE + "/repeats")
    @login_required
    def finance_split_repeats():
        _who()
        from .. import import_link
        return render_template("finance_split_repeats.html", tab="split", found=import_link.overview(get_conn()))

    def _owner_only() -> None:
        from .common import current_user
        if current_user()["role"] != "owner":
            abort(403)

    @app.route(PAGE + "/repeats/<int:row_id>", methods=["POST"])
    @login_required
    def finance_split_repeat_choose(row_id):
        _owner_only()
        from .. import import_link
        try:
            import_link.choose(get_conn(), row_id, request.form.get("order", ""), local_iso(), author())
            flash("Сохранено. Запись в журнале, отменить можно здесь же.")
        except ValueError as err:
            flash(str(err))
        return redirect(PAGE + "/repeats")

    @app.route(PAGE + "/repeats/<int:row_id>/undo", methods=["POST"])
    @login_required
    def finance_split_repeat_undo(row_id):
        _owner_only()
        from .. import import_link
        try:
            import_link.unchoose(get_conn(), row_id, local_iso(), author())
            flash("Выбор отменён.")
        except ValueError as err:
            flash(str(err))
        return redirect(PAGE + "/repeats")

    @app.route(PAGE + "/import/<int:batch_id>/cancel", methods=["POST"])
    @login_required
    def finance_split_import_cancel(batch_id):
        _who()
        conn = get_conn()
        try:
            fs.cancel_import(conn, batch_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            return _fail(err)
        flash("Импорт отменён: его строки больше не считаются, его расходы помечены удалёнными (видны в журнале).")
        return redirect(PAGE)

    @app.route("/finance/advance", methods=["POST"])
    @login_required
    def finance_advance_save():
        _who()
        conn = get_conn()
        form = request.form
        try:
            form_once.take(conn, form_once.of(form), local_iso())
            fs.add_advance(conn, form.get("day"), form.get("giver"), form.get("holder"), form.get("amount"), form.get("comment"),
                           local_iso(), author())
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Записано: выдано на расходы.")
        return redirect("/finance?from=%s&to=%s" % (form.get("from", ""), form.get("to", "")))

    @app.route("/finance/advance/<int:row_id>/delete", methods=["POST"])
    @login_required
    def finance_advance_delete(row_id):
        _who()
        conn = get_conn()
        try:
            fs.delete_advance(conn, row_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
        else:
            flash("Запись удалена (видна в журнале).")
        return redirect("/finance?from=%s&to=%s" % (request.form.get("from", ""), request.form.get("to", "")))
