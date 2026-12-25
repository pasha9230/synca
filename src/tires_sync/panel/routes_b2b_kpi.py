"""«B2B → Программы (KPI)» (b2b_kpi; the owner 2026-12-25): the list of the programs, «К начислению» (the last finished period: «Начислить»,
«Отказать», «Отменить»), the progress of the clients in the current period, the bonus balances; a program's form (a new version with
«Действует с»), its history with «Отменить», «Проверить на прошлом месяце»; the bonus of a client («Списать бонус», «Отменить»).
Section «users» as the rest of B2B: the owner changes and gives, the partner looks."""
from __future__ import annotations

from flask import abort, current_app, flash, redirect, render_template, request

from .. import b2b_clients, b2b_kpi as kpi, users
from .common import author, get_conn, now_iso
from .routes_b2b_clients import client_or_404, section_values


def _today() -> str:
    from .routes_orders import local_iso
    return local_iso()[:10]


def _flash_error(err) -> None:
    flash(str(err), "field:" + err.field if err.field else "error")


def _form_values(conn, today: str) -> dict:
    """What the program's form draws: the levels, the types, the clients, the brands."""
    from . import routes_client_terms
    from .. import b2b_program
    try:
        brands = routes_client_terms.brand_choices(current_app, conn)
    except Exception:                                        # noqa: BLE001 - no unload yet: the brands written stay choosable
        current_app.logger.exception("b2b kpi: the brands")
        brands = []
    return {"tiers": b2b_program.settings(conn)["tiers"], "kinds": b2b_clients.KINDS, "people": kpi.clients(conn), "brands": brands,
            "PERIODS": kpi.PERIODS, "WHO": kpi.WHO, "MODES": kpi.MODES, "METHODS": kpi.METHODS, "BONUS_KINDS": kpi.BONUS_KINDS,
            "ACCRUE": kpi.ACCRUE, "SEASONS": kpi.SEASONS, "today": today}


def register(app) -> None:
    @app.route("/b2b/kpi")
    def b2b_kpi_page():
        conn = get_conn()
        today = _today()
        progs = kpi.programs(conn, today)
        names = {c["login"]: c["name"] for c in kpi.clients(conn, with_deleted=True)}
        return render_template("b2b_kpi.html", progs=progs, words={p["id"]: kpi.summary_words(conn, p["data"]) for p in progs},
                               give=kpi.to_give(conn, today), progress=kpi.progress_table(conn, today), balances=kpi.bonus_balances(conn),
                               names=names, period_words=kpi.period_words, status=kpi.STATUS, today=today, **section_values(conn, "programs"))

    @app.route("/b2b/kpi/new")
    def b2b_kpi_new_page():
        conn = get_conn()
        today = _today()
        return render_template("b2b_kpi_program.html", p=None, data=None, since=kpi.bounds(kpi.period_of("month", today))[0], chk=None,
                               **_form_values(conn, today), **section_values(conn, "programs"))

    @app.route("/b2b/kpi/new", methods=["POST"])
    def b2b_kpi_create():
        conn = get_conn()
        try:
            pid = kpi.create(conn, request.form, _today(), now_iso(), author())
        except kpi.KpiError as err:
            _flash_error(err)
            return redirect("/b2b/kpi/new")
        flash("Программа создана. Она начнёт действовать, когда включена.", "ok")
        return redirect("/b2b/kpi/%d" % pid)

    @app.route("/b2b/kpi/<int:pid>")
    def b2b_kpi_program_page(pid):
        conn = get_conn()
        today = _today()
        found = kpi.program(conn, pid, today)
        if found is None:
            abort(404)
        chk = kpi.check(conn, pid, today) if request.args.get("check") == "1" else None
        since = kpi.bounds(kpi.next_period(kpi.period_of(found["data"]["period"], today)))[0]
        return render_template("b2b_kpi_program.html", p=found, data=found["data"], since=since, chk=chk, period_words=kpi.period_words,
                               awards=kpi.awards(conn, program_id=pid, limit=50), names={c["login"]: c["name"] for c in kpi.clients(conn, with_deleted=True)},
                               status=kpi.STATUS, **_form_values(conn, today), **section_values(conn, "programs"))

    @app.route("/b2b/kpi/<int:pid>", methods=["POST"])
    def b2b_kpi_save(pid):
        try:
            changed = kpi.save(get_conn(), pid, request.form, _today(), now_iso(), author())
            flash("Сохранено: новая версия программы действует с даты «Действует с»." if changed else "Ничего не изменилось.", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/kpi/%d" % pid)

    @app.route("/b2b/kpi/<int:pid>/undo/<int:vid>", methods=["POST"])
    def b2b_kpi_version_undo(pid, vid):
        try:
            kpi.undo_version(get_conn(), pid, vid, now_iso(), author())
            flash("Версия отменена: снова действует предыдущая.", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/kpi/%d#history" % pid)

    @app.route("/b2b/kpi/<int:pid>/give", methods=["POST"])
    def b2b_kpi_give(pid):
        try:
            done = kpi.give(get_conn(), pid, request.form.get("period", ""), request.form.getlist("login"), _today(), now_iso(), author())
            flash("Начислено клиентам: %d." % len(done) if done else "Начислять некому: обновите страницу.", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/kpi#give")

    @app.route("/b2b/kpi/<int:pid>/refuse", methods=["POST"])
    def b2b_kpi_refuse(pid):
        try:
            kpi.refuse(get_conn(), pid, request.form.get("period", ""), request.form.get("login", ""), request.form.get("reason", ""),
                       _today(), now_iso(), author())
            flash("Отказано; причина — в журнале.", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/kpi#give")

    @app.route("/b2b/kpi/award/<int:aid>/undo", methods=["POST"])
    def b2b_kpi_award_undo(aid):
        back = request.form.get("back", "")
        try:
            found = kpi.undo_award(get_conn(), aid, request.form.get("reason", ""), now_iso(), author())
            flash("Начисление отменено." if found["status"] == "accrued" else "Отказ отменён: клиент снова в списке «К начислению».", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        login = users.normalize(back)
        return redirect("/b2b/c/%s/program#kpi" % login if back and b2b_clients.is_client(get_conn(), login) else "/b2b/kpi#give")

    @app.route("/b2b/c/<login>/kpi/writeoff", methods=["POST"])
    def b2b_kpi_writeoff(login):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            amount = kpi.writeoff(conn, login, request.form, _today(), now_iso(), author())
            flash("Списано с бонусного баланса: %s ₽." % kpi._rub(amount), "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/c/%s/program#kpi" % login)

    @app.route("/b2b/c/<login>/kpi/writeoff/<int:entry_id>/undo", methods=["POST"])
    def b2b_kpi_writeoff_undo(login, entry_id):
        conn = get_conn()
        login = client_or_404(conn, login)
        try:
            kpi.undo_writeoff(conn, login, entry_id, request.form.get("reason", ""), now_iso(), author())
            flash("Списание отменено: бонус вернулся на баланс.", "ok")
        except kpi.KpiError as err:
            _flash_error(err)
        return redirect("/b2b/c/%s/program#kpi" % login)
