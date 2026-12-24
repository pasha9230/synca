"""«Заказы и доставка → Работа с поставщиком» (the owner 2026-12-24): the regular work with the supplier in one group of tabs — «Списание
КМ» (/orders/km, routes_km), «Возвраты» (/supplier/returns, here), «Письма» (/supplier/mail, the journal) and «Шаблоны»
(/supplier/templates; both routes_supplier_mail). The former addresses (/supplier-mail, /orders/templates/supplier) lead to the new ones.

«Возвраты» (supplier_returns): the office only — the owner and the partner (the right «supplier»), never a point (check_access: no point page).
The letter of a point is sent only by «Проверить и отправить» (a confirmation); «Согласовано» and «Забрали» are the actions of /oth
(oth_point_return.act_for_orders without a file, sent_back), done here for the orders ticked."""
from __future__ import annotations

import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import mail_book as book, order_oth, oth_point_return, supplier_mail as mail, supplier_returns as sr
from .common import author, current_user, get_conn, has_right, login_required

TABS = (("km", "Списание КМ", "/orders/km"), ("returns", "Возвраты", "/supplier/returns"), ("mail", "Письма", "/supplier/mail"),
        ("templates", "Шаблоны", "/supplier/templates"))


def _office() -> bool:
    return current_user()["role"] not in ("point", "client", "driver")


def may_returns() -> bool:
    return _office() and has_right("supplier")


def tabs(active: str) -> list:
    """The tabs of the group this person may open (KM: «supplier» or «oth_return», the rest: «supplier»)."""
    if not _office():
        return []
    out = []
    for key, title, href in TABS:
        if key == "km" and not has_right(("supplier", "oth_return")):
            continue
        if key != "km" and not has_right("supplier"):
            continue
        out.append({"key": key, "title": title, "href": href, "on": key == active})
    return out


def _need() -> None:
    if not may_returns():
        abort(403)


def register(app) -> None:
    app.jinja_env.globals["supplier_tabs"] = tabs

    def box():
        return app.config.get("SECRET_BOX")

    @app.route("/supplier")
    @login_required
    def supplier_work_page():
        shown = tabs("")
        if not shown:
            abort(403)
        first = next((t for t in shown if t["key"] == "returns"), shown[0])
        return redirect(first["href"])

    @app.route("/supplier/returns")
    @login_required
    def supplier_returns_page():
        _need()
        from .routes_orders import local_now
        conn = get_conn()
        now = local_now().replace(tzinfo=None, microsecond=0)
        today = now.date().isoformat()
        items = sr.rows(conn, today)
        groups = sr.by_point(items)
        drafts = sr.open_drafts(conn)
        state = request.args.get("st", "")
        state = state if state in sr.NAMES else ""
        totals = {k: sum(g["counts"][k] for g in groups) for k in sr.NAMES}
        s = sr.schedule(conn)
        nxt = sr.next_slot(s, now, sr._last(conn))
        return render_template("supplier_returns.html", groups=groups, drafts=drafts, names=sr.NAMES, hints=sr.HINTS, levels=sr.LEVELS,
                               st=state, totals=totals, s=s, modes=sr.MODES, weekdays=sr.WEEKDAYS, days_max=sr.DAYS_MAX,
                               schedule_text=sr.describe(s), next_text=nxt.strftime("%d.%m %H:%M") if nxt else "",
                               pickup=order_oth.next_return_date(now), today=today, lacking=mail.lacking(conn, "order"),
                               defaults=book.defaults_text(conn, "order"), template_on=mail.enabled(conn, mail.RETURNS))

    def _back(anchor=""):
        st = request.form.get("st", "")
        return redirect("/supplier/returns" + ("?st=" + st if st in sr.NAMES else "") + anchor)

    @app.route("/supplier/returns/schedule", methods=["POST"])
    @login_required
    def supplier_returns_schedule():
        _need()
        from .routes_orders import local_iso
        try:
            sr.save_schedule(get_conn(), request.form, local_iso(), author())
        except sr.ReturnsError as err:
            flash(str(err), "error")
        except sqlite3.Error:
            get_conn().rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.", "error")
        else:
            flash("Расписание черновиков сохранено. Письма сами не уходят — только по кнопке «Проверить и отправить».", "ok")
        return _back("#schedule")

    @app.route("/supplier/returns/draft", methods=["POST"])
    @login_required
    def supplier_returns_draft():
        _need()
        from .routes_orders import local_iso, local_now
        conn = get_conn()
        point_id = request.form.get("point", type=int) or 0
        try:
            got = sr.make_draft(conn, sr.rows(conn, local_now().date().isoformat()), point_id, local_iso(), author())
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, черновик не собран. Нажмите ещё раз.", "error")
            return _back()
        if not got:
            flash("У точки нет возвратов, о которых нужно писать.", "error")
            return _back()
        return redirect("/supplier/returns/drafts/%d" % got)

    @app.route("/supplier/returns/drafts/<int:draft_id>")
    @login_required
    def supplier_returns_draft_page(draft_id):
        _need()
        from .routes_orders import local_now
        conn = get_conn()
        draft = sr.get_draft(conn, draft_id)
        if draft is None:
            abort(404)
        cards = sr.draft_cards(conn, draft)
        d = sr.letter(conn, cards, local_now().replace(tzinfo=None, microsecond=0))
        point = cards[0]["point"]["name"] if cards and cards[0].get("point") else ""
        return render_template("supplier_mail_send.html", c=None, key=mail.RETURNS, items=[], d=d, km=None, group={"draft": draft, "cards": cards,
                               "point": point}, pick=book.pick_view(conn, "order"), lacking=mail.lacking(conn, "order"),
                               action="/supplier/returns/drafts/%d/send" % draft_id, back="/supplier/returns",
                               sent=[])

    @app.route("/supplier/returns/drafts/<int:draft_id>/send", methods=["POST"])
    @login_required
    def supplier_returns_send(draft_id):
        _need()
        from .routes_orders import local_iso
        conn = get_conn()
        f = request.form
        try:
            got = sr.send_draft(conn, box(), draft_id, f.get("subject"), f.get("body"), f, local_iso(), author())
        except (mail.MailError, sr.ReturnsError) as err:
            flash(str(err), "error")
            return redirect("/supplier/returns/drafts/%d" % draft_id)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята: письмо не отправлено. Нажмите ещё раз.", "error")
            return redirect("/supplier/returns/drafts/%d" % draft_id)
        if got["ok"]:
            flash("Письмо о возвратах отправлено на %s. В карточках заказов %s записано событие." % (
                got["to"], ", ".join("№%d" % i for i in got["orders"])), "ok")
            return redirect("/supplier/returns")
        flash("Письмо не отправлено: %s Оно сохранено во вкладке «Письма», его можно повторить." % got["error"], "error")
        return redirect("/supplier/returns/drafts/%d" % draft_id)

    @app.route("/supplier/returns/drafts/<int:draft_id>/drop", methods=["POST"])
    @login_required
    def supplier_returns_drop(draft_id):
        _need()
        from .routes_orders import local_iso
        if sr.drop_draft(get_conn(), draft_id, local_iso(), author()):
            flash("Черновик убран. Письмо не отправлялось.", "ok")
        return _back()

    @app.route("/supplier/returns/agree", methods=["POST"])
    @login_required
    def supplier_returns_agree():
        """«Согласовано на дату» of the orders ticked: as «Согласованы» of /oth (oth_point_return.act_for_orders without a file)."""
        _need()
        from .routes_orders import local_iso, local_now
        moment = local_now()
        try:
            done = oth_point_return.act_for_orders(get_conn(), request.form.getlist("order"), request.form.get("return_date"), "", b"",
                                                   moment.date(), local_iso(), author())
        except order_oth.OthError as err:
            flash(str(err), "error")
            return _back()
        if done["agreed"]:
            day = "%s.%s" % (done["date"][8:10], done["date"][5:7])
            flash("Возврат согласован на %s: заказы %s. Точка увидит дату и подпишет акт МХ-3.%s%s" % (
                day, ", ".join("№%d" % i for i in done["agreed"]), order_oth.off_day_note(done["date"]), order_oth.late_note(done["date"], moment)), "ok")
        for card_id, why in done["failed"].items():
            flash("Заказ №%d не согласован: %s" % (card_id, why), "error")
        return _back()

    @app.route("/supplier/returns/taken", methods=["POST"])
    @login_required
    def supplier_returns_taken():
        """«Забрали» of the orders ticked: as «Вернули поставщику» of /oth (oth_point_return.sent_back: the act, the refund, the stage)."""
        _need()
        from .routes_orders import local_iso
        try:
            done = oth_point_return.sent_back(get_conn(), request.form.getlist("order"), local_iso(), author())
        except order_oth.OthError as err:
            flash(str(err), "error")
            return _back()
        if done["done"]:
            flash("Отмечено: поставщик забрал, заказы %s." % ", ".join("№%d" % i for i in done["done"]), "ok")
        for card_id, why in done["failed"].items():
            flash("Заказ №%d не отмечен: %s" % (card_id, why), "error")
        return _back()
