"""«Финансы → Отчёт за период» (the owner 2026-12-01; period_report.py): the week / month report, «Требует решения», «Закрыть период»,
«Кто кому сколько» with «Выплачено», the cards for a phone, the act and the history. The owner and the partner only, as the rest of
«Финансы»: the pages in «analytics» (the money right), the posts in «orders» with the money right; each view checks the role itself."""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import urlencode

from flask import Response, abort, current_app, flash, redirect, render_template, request

from .. import finance, finance_ledger, form_once, order_channel, period_report as pr
from .common import SUMS_PAGES, author, get_conn, login_required, once_answer
from .routes_finance import _names, _who
from .routes_orders import local_iso, local_now

PAGE = "/finance/report"
# the act, the cards for a phone and «Кто кому сколько» are the split of the profit whole; the page itself hides its parts.
# «Закрыть период» fixes that split for good: only by who sees what is fixed (as the wizard, finance_close_do)
SUMS_PAGES.update({"finance_report_" + name: "profit" for name in ("act", "saved_act", "cards", "saved_cards", "send", "settle", "settle_undo", "close")})
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _chosen(args, conn):
    """(kind, start, end) of the request; by default the latest week (month) whose report moment has come."""
    kind = args.get("kind", "week")
    kind = kind if kind in pr.KINDS else "week"
    try:
        if kind == "custom":
            return (kind,) + pr.check_span(kind, args.get("from", ""), args.get("to", ""))
        day = args.get("from", "")
        if day:
            return (kind,) + pr.check_span(kind, day, day)
    except finance.FinanceError:
        pass
    return (kind,) + pr.latest(kind, local_now(), pr.settings(conn)["draft_time"])


def _query(kind: str, start: str, end: str) -> str:
    return urlencode({"kind": kind, "from": start, "to": end})


def _back(form) -> str:
    kind, start, end = form.get("kind", ""), form.get("from", ""), form.get("to", "")
    if form.get("report_id", "").isdigit():
        return "%s/%s" % (PAGE, form["report_id"])
    return PAGE + ("?" + _query(kind, start, end) if kind and start else "")


def _shift(kind: str, start: str, end: str, step: int):
    if kind == "custom":
        return None
    day = date.fromisoformat(start if step < 0 else end)
    return pr.span(kind, (day + timedelta(days=step)).isoformat())


def _view(conn, kind: str, start: str, end: str, kept=None):
    today = local_iso()[:10]
    closed = kept and kept["status"] == "closed"
    report = kept["data"] if closed else pr.build(conn, kind, start, end)
    covered = report.get("covered") or [] if closed else [p["id"] for p in pr.coverage(conn, start, end)[0]]
    wallets = [w for w in finance_ledger.wallets(conn) if not w["key"].startswith(finance_ledger.GIVEN)]
    return render_template("period_report.html", r=report, kind=kind, start=start, end=end, kept=kept, closed=closed, today=today,
                           kinds=pr.KINDS, prev=_shift(kind, start, end, -1), next=_shift(kind, start, end, 1), query=_query(kind, start, end),
                           settle=pr.settlements(conn, covered) if closed else [], fixes=pr.corrections(conn, covered),
                           wallets=wallets, history=pr.history(conn), settings=pr.settings(conn), chats=pr.chats(conn),
                           sends=pr.sends(conn, kept["id"]) if kept else [], names=_names(conn), can_close=end < today,
                           channel_choices=order_channel.choices(conn), back_path=request.full_path.rstrip("?"))


def register(app) -> None:
    @app.route(PAGE)
    @login_required
    def finance_report_page():
        _who()
        conn = get_conn()
        kind, start, end = _chosen(request.args, conn)
        kept = pr.find(conn, kind, start, end)
        if kept and kept["status"] == "closed":
            return redirect("%s/%d" % (PAGE, kept["id"]))
        return _view(conn, kind, start, end, kept)

    @app.route(PAGE + "/<int:report_id>")
    @login_required
    def finance_report_view(report_id):
        _who()
        conn = get_conn()
        kept = pr.get(conn, report_id)
        if kept is None:
            abort(404)
        return _view(conn, kept["kind"], kept["start"], kept["end"], kept)

    def _report_of(report_id=None):
        conn = get_conn()
        if report_id is not None:
            kept = pr.get(conn, report_id)
            if kept is None:
                abort(404)
            if kept["status"] == "closed":
                return kept["data"], kept
            return pr.build(conn, kept["kind"], kept["start"], kept["end"]), None
        kind, start, end = _chosen(request.args, conn)
        return pr.build(conn, kind, start, end), None

    def _act(report, kept):
        closed = {"closed_at": kept["closed_at"], "closed_by": _names(get_conn())(kept["closed_by"])} if kept else None
        name = "otchet_%s_%s.xlsx" % (report["start"], report["end"])
        return Response(pr.act_xlsx(report, closed), mimetype=XLSX, headers={"Content-Disposition": "attachment; filename=%s" % name})

    def _cards(report, kept):
        html = render_template("period_cards.html", c=pr.cards(report), draft=kept is None)
        headers = {}
        if request.args.get("download"):
            headers["Content-Disposition"] = "attachment; filename=kartochki_%s_%s.html" % (report["start"], report["end"])
        return Response(html, mimetype="text/html", headers=headers)

    @app.route(PAGE + "/act.xlsx")
    @login_required
    def finance_report_act():
        _who()
        return _act(*_report_of())

    @app.route(PAGE + "/<int:report_id>/act.xlsx")
    @login_required
    def finance_report_saved_act(report_id):
        _who()
        return _act(*_report_of(report_id))

    @app.route(PAGE + "/cards")
    @login_required
    def finance_report_cards():
        _who()
        return _cards(*_report_of())

    @app.route(PAGE + "/<int:report_id>/cards")
    @login_required
    def finance_report_saved_cards(report_id):
        _who()
        return _cards(*_report_of(report_id))

    def _post(action, done: str):
        conn = get_conn()
        try:
            got = action(conn)
            conn.commit()
        except form_once.Repeated as err:
            conn.rollback()
            once_answer(err)
            return redirect(_back(request.form))
        except finance.FinanceError as err:
            conn.rollback()
            flash(str(err))
            return redirect(_back(request.form))
        except Exception as err:      # noqa: BLE001 - e.g. a draft written by the tick at the same moment: nothing is kept, said
            conn.rollback()
            flash("Не получилось (%s): обновите страницу и повторите." % type(err).__name__)
            return redirect(_back(request.form))
        if done:
            flash(done)
        return redirect(got if isinstance(got, str) else _back(request.form))

    @app.route(PAGE + "/issue", methods=["POST"])
    @login_required
    def finance_report_issue():
        _who()
        form = request.form
        return _post(lambda conn: pr.set_done(conn, form.get("key"), form.get("title"), form.get("done") == "1", local_iso(), author()), "")

    @app.route(PAGE + "/close", methods=["POST"])
    @login_required
    def finance_report_close():
        _who()
        form = request.form

        def act(conn):
            return "%s/%d" % (PAGE, pr.close(conn, form.get("kind", ""), form.get("from"), form.get("to"), local_iso(), author()))
        return _post(act, "Период закрыт. Правки его записей запрещены; исправление — корректировкой следующего периода.")

    @app.route(PAGE + "/settle", methods=["POST"])
    @login_required
    def finance_report_settle():
        _who()
        form = request.form
        return _post(lambda conn: pr.settle(conn, form.get("period_id"), form.get("member"), form.get("amount"), form.get("day"), form.get("wallet"),
                                            local_iso(), author(), once=form_once.of(form)), "Выплата записана в журнал операций.")

    @app.route(PAGE + "/settle/<int:settle_id>/undo", methods=["POST"])
    @login_required
    def finance_report_settle_undo(settle_id):
        _who()
        return _post(lambda conn: pr.unsettle(conn, settle_id, local_iso(), author()), "Выплата отменена, операция удалена из журнала.")

    @app.route(PAGE + "/settings", methods=["POST"])
    @login_required
    def finance_report_settings():
        _who()
        return _post(lambda conn: pr.save_settings(conn, request.form, local_iso(), author()), "Настройки отчёта сохранены.")

    @app.route(PAGE + "/send", methods=["POST"])
    @login_required
    def finance_report_send():
        """«Отправить карточки (ещё раз)»: the cards of the report to the Telegram chats of the settings (period_report.send_cards); a
        period without a row gets its draft first."""
        _who()
        conn = get_conn()
        form = request.form
        try:
            if form.get("report_id", "").isdigit():
                report_id = int(form["report_id"])
            else:
                kind = form.get("kind", "")
                start, end = pr.check_span(kind, form.get("from"), form.get("to"))
                kept = pr.find(conn, kind, start, end)
                report_id = kept["id"] if kept else pr.make_draft(conn, kind, start, end, local_iso(), author())
                conn.commit()
            got = pr.send_cards(conn, current_app.config.get("SECRET_BOX"), report_id, local_iso(), author())
            conn.commit()
        except finance.FinanceError as err:
            conn.rollback()
            flash("Карточки не отправлены: %s" % err)
            return redirect(_back(form))
        except Exception as err:      # noqa: BLE001 - a font on the server: only its kind is said (never a text of a request)
            conn.rollback()
            flash("Карточки не отправлены (%s)." % type(err).__name__)
            return redirect(_back(form))
        flash(got["text"][:1].upper() + got["text"][1:] + ".")
        return redirect("%s/%d" % (PAGE, report_id))
