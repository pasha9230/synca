"""«Заказы → Списание КМ» (km_queue, the owner 2026-12-07): «Обзор», «К списанию», «Не реализовано». The owner, the partner and the
operator look (NEEDS: «supplier» or «oth_return»); the owner and the partner mark and take out of the queue («supplier»). A point never."""
from __future__ import annotations

import re
import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import mail_book
from .. import km_auto, km_done, km_edited, km_files, km_mark, km_queue, order_points as points_store
from ..orders import OrderError
from .common import author, get_conn, has_right, login_required
from .routes_orders import local_iso, local_now

LOOK = ("supplier", "oth_return")                     # the owner, the partner, the operator (NEEDS checks only a POST)
TABS = {"overview": "Обзор", "queue": "К списанию", "done": "Списано", "unreal": "Не реализовано", "files": "Файлы", "schedule": "Расписание и отправка",
        "history": "История"}


def _int(value):
    value = str(value or "").strip()
    return int(value) if value.isascii() and value.isdigit() else None


def _filters():
    code = request.args.get("st", "")
    return {"point_id": _int(request.args.get("p")), "code": code if code in km_queue.WON else "", "old": request.args.get("old") == "1",
            "query": request.args.get("q", "").strip()[:60]}


def _day_arg(name):
    value = request.args.get(name, "").strip()
    return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else ""


def _done_filters():
    how = request.args.get("how", "")
    return {"query": request.args.get("q", "").strip()[:60], "since": _day_arg("from"), "until": _day_arg("to"),
            "method": how if how in km_done.METHODS else "", "file_id": _int(request.args.get("file"))}


def _columns(chosen):
    """The rows of «Колонки файла на списание»: the chosen ones first in their order (with it), then the others."""
    order = {k: i for i, k in enumerate(chosen, start=1)}
    rows = [{"key": k, "head": head, "name": name, "on": k in order, "order": order.get(k, "")} for k, head, name, _w in km_files.COLUMNS]
    return sorted(rows, key=lambda r: (not r["on"], r["order"] or 0))


def _next_file(conn, today):
    """The preview of the file the schedule (or «Сформировать сейчас» for the whole queue) would make now; None — the queue is empty."""
    ids = km_files.pick(conn, today)
    if not ids:
        return None
    try:
        return km_files.preview_ours(conn, ids, today)
    except km_files.FileError:
        return None


def _pick_args(form):
    """The choice of «Сформировать сейчас»: the days of the sale from / to, or sold more than N days ago (all empty — the whole queue)."""
    def day(name):
        value = str(form.get(name, "")).strip()
        return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else ""
    older = str(form.get("older", "")).strip()
    return {"since": day("from"), "until": day("to"), "older": int(older) if older.isascii() and older.isdigit() and len(older) <= 4 else None}


def _day_form(value):
    value = str(value or "").strip()
    return value if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else ""


def register(app) -> None:
    @app.route("/orders/km")
    @login_required
    def orders_km_page():
        if not has_right(LOOK):
            abort(403)
        conn = get_conn()
        today = local_now().date()
        tab = request.args.get("tab", "overview")
        tab = tab if tab in TABS else "overview"
        f, kind = _filters(), request.args.get("u", "")
        kind = kind if kind in km_queue.UNREAL else ""
        nonum = tab == "queue" and request.args.get("nonum") == "1"        # «Без № MIM (не в очереди)» of «Обзор»
        data = dict(tab=tab, tabs=TABS, f=f, kind=kind, nonum=nonum, old_days=km_queue.OLD_DAYS, from_day=km_queue.FROM_DAY,
                    returned_days=km_queue.RETURNED_DAYS, rows=None, unreal=None)
        if tab == "overview":                                                # only the totals
            rows, unreal = km_queue.queue(conn, today, with_bonus=True), km_queue.unrealized(conn, today)
            data.update(rows=rows, unreal=unreal, view=km_queue.overview(rows, unreal, len(km_queue.queue(conn, today, no_number=True))),
                        auto=km_auto.overview(conn, local_now().replace(microsecond=0)),
                        done_count=conn.execute("SELECT COUNT(*) FROM order_card WHERE codes_written_off_at != ''").fetchone()[0])
        elif tab == "done":
            rows, df = km_done.written(conn, today), _done_filters()
            data.update(done=rows, shown=km_done.filtered(rows, **df), df=df, methods=km_done.METHODS,
                        done_files=sorted({r["file_no"] for r in rows if r["file_no"]}))
        elif tab == "queue":
            rows = km_queue.queue(conn, today, no_number=nonum, with_bonus=not nonum)
            shown = km_queue.filtered(rows, **f)
            data.update(rows=rows, shown=shown, total=None if nonum else km_queue.total_bonus(shown), bonus_text=km_queue.bonus_text,
                        bonus_head=km_queue.BONUS_HEAD, points=points_store.list_points(conn),
                        skipped=[] if nonum else km_queue.skipped(conn))
        elif tab == "files":
            try:
                km_files.purge(conn, today)
            except sqlite3.Error:                                   # busy: the next opening clears them
                conn.rollback()
            files = km_files.list_files(conn)
            data.update(files=km_files.by_number([f for f in files if f["status"] not in (km_files.DRAFT, km_files.DELETED)]),
                        repeats=km_files.repeats(files), nos=km_files.numbers(conn),
                        drafts=[f for f in km_files.list_files(conn) if f["status"] == km_files.DRAFT], who=km_files.last_who(conn),
                        today=today.isoformat(), file_max=km_files.FILE_MAX // (1024 * 1024))
        elif tab == "history":
            rounds = km_files.history(conn) + [dict(p, id=None) for p in km_done.presses(conn)]
            data.update(rounds=sorted(rounds, key=lambda r: r["when"] or "", reverse=True))
        elif tab == "schedule":
            data.update(schedules=km_auto.schedules(conn), weekdays=km_auto.WEEKDAYS, s=km_auto.settings(conn), mail=km_auto.preview(conn),
                        vars=km_auto.VARS, next_run=km_auto.when_text(km_auto.next_run(conn, local_now().replace(microsecond=0))),
                        days_max=km_auto.DAYS_MAX, columns=_columns(km_auto.settings(conn)["columns"]), brands=km_auto.brands_text(conn), builtin=km_files.BRANDS, next_file=_next_file(conn, today) if request.args.get("preview") == "1" else None,
                        asked=request.args.get("preview") == "1", mail_defaults=mail_book.defaults_text(conn, "km"))
        else:
            unreal = km_queue.unrealized(conn, today)
            data.update(unreal=unreal, unreal_shown=[r for r in unreal if r["kind"] == kind] if kind else unreal,
                        counts=km_queue.unreal_counts(unreal))
        return render_template("orders_km.html", **data)

    @app.route("/orders/km/export.xlsx")
    @login_required
    def orders_km_export():
        if not has_right(LOOK):
            abort(403)
        try:
            data = km_queue.export(km_queue.filtered(km_queue.queue(get_conn(), local_now().date(), with_bonus=True), **_filters()))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl.")
            return redirect("/orders/km?tab=queue")
        resp = app.response_class(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Content-Disposition"] = 'attachment; filename="km-%s.xlsx"' % local_now().date().isoformat()
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/orders/km/done.xlsx")
    @login_required
    def orders_km_done_export():
        """«Списано» → «Excel» of the rows as filtered."""
        if not has_right(LOOK):
            abort(403)
        try:
            data = km_done.export(km_done.filtered(km_done.written(get_conn(), local_now().date()), **_done_filters()))
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl.")
            return redirect("/orders/km?tab=done")
        resp = app.response_class(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Content-Disposition"] = 'attachment; filename="km-spisano-%s.xlsx"' % local_now().date().isoformat()
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/orders/km/unmark", methods=["POST"])
    @login_required
    def orders_km_unmark():
        """«Снять отметку» of the ticked orders of «Списано»: first «было → станет» with the reason; «confirm=yes» of that page takes it off."""
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        reason = " ".join(request.form.get("reason", "").split())[:km_done.REASON_MAX]
        if not ids:
            flash("Отметьте галочками заказы.")
            return redirect("/orders/km?tab=done")
        if not reason:
            flash("Укажите причину: без неё отметку не снять.")
            return redirect("/orders/km?tab=done")
        conn = get_conn()
        try:
            if request.form.get("confirm") != "yes":
                return render_template("orders_km_unmark.html", plan=km_done.preview_unmark(conn, ids, local_now().date()), reason=reason)
            done = km_done.unmark(conn, ids, reason, local_iso(), author())
        except OrderError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash("Отметка «Списание» снята: %d. Причина записана в журнал заказа, Google-таблица обновится сама." % done, "ok")
        return redirect("/orders/km?tab=done")

    @app.route("/orders/km/mark", methods=["POST"])
    @login_required
    def orders_km_mark_ids():
        """«Отметить списание» of the ticked orders: the same «было → станет» as the numbers pasted; nothing saved until «Подтвердить»."""
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        if not ids:
            flash("Отметьте галочками заказы.")
            return redirect("/orders/km?tab=queue")
        return render_template("orders_km_mark.html", text="", plan=km_mark.preview_ids(get_conn(), ids), back="/orders/km?tab=queue")

    @app.route("/orders/km/skip", methods=["POST"])
    @login_required
    def orders_km_skip():
        """«Убрать выбранные из очереди»: first the page of the confirmation with the number of the orders and the reason; «confirm=yes»
        of that page takes them out."""
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        reason = " ".join(request.form.get("reason", "").split())[:km_queue.REASON_MAX]
        if not ids:
            flash("Отметьте галочками заказы.")
            return redirect("/orders/km?tab=queue")
        if not reason:
            flash("Укажите причину: без неё из очереди не убрать.")
            return redirect("/orders/km?tab=queue")
        conn = get_conn()
        if request.form.get("confirm") != "yes":
            lines = km_queue._lines(conn, sorted(set(ids)), local_now().date())
            return render_template("orders_km_skip.html", rows=[lines[i] for i in sorted(lines)], reason=reason)
        try:
            done = km_queue.skip(conn, ids, reason, local_iso(), author())
        except OrderError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash("Убрано из очереди: %d. Причина записана в журнал заказа." % done, "ok")
        return redirect("/orders/km?tab=queue")

    @app.route("/orders/km/unskip/<int:card_id>", methods=["POST"])
    @login_required
    def orders_km_unskip(card_id):
        if km_queue.unskip(get_conn(), card_id, local_iso(), author()):
            flash("Заказ №%d снова в очереди «К списанию»." % card_id, "ok")
        return redirect("/orders/km?tab=queue")

    # ---- «Файлы» and «История» (km_files, stage 2) -------------------------------------------------------------------------------------

    def _file_or_404(conn, file_id):
        f = km_files.get_file(conn, file_id)
        if not f:
            abort(404)
        return f

    @app.route("/orders/km/file", methods=["POST"])
    @login_required
    def orders_km_file_make():
        """«Сформировать файл на списание» of the orders ticked in «К списанию»."""
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        conn = get_conn()
        try:
            file_id = km_files.make_ours(conn, ids, local_now().date(), local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km?tab=queue")
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, файл не сформирован. Нажмите ещё раз.")
            return redirect("/orders/km?tab=queue")
        flash("Файл на списание сформирован: «Скачать», отправьте его MIM и нажмите «Отправил».", "ok")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/file/now", methods=["POST"])
    @login_required
    def orders_km_file_now():
        """«Сформировать сейчас» (the owner 2026-12-09): the orders of «К списанию» by the period of the sale or its age; first the preview
        (the first lines and «Итого» with the chosen columns), «Сформировать» of that page makes the file — only if the orders are the same."""
        conn, today = get_conn(), local_now().date()
        args = _pick_args(request.form)
        if args["since"] and args["until"] and args["since"] > args["until"]:
            flash("Период: дата «с» позже даты «по».")
            return redirect("/orders/km?tab=schedule")
        ids = km_files.pick(conn, today, **args)
        if not ids:
            flash("Под условия не попал ни один заказ «К списанию» (заказы в неотправленном файле не берутся).")
            return redirect("/orders/km?tab=schedule")
        seen = sorted(i for i in (_int(v) for v in request.form.getlist("order")) if i)
        try:
            columns = km_files.chosen_columns(conn)
            same = seen == sorted(ids) and request.form.get("cols", "") == ",".join(columns)
            if request.form.get("confirm") != "yes" or not same:
                if request.form.get("confirm") == "yes":
                    flash("Очередь или колонки изменились после предпросмотра — проверьте ещё раз.")
                return render_template("orders_km_make.html", plan=km_files.preview_ours(conn, ids, today), args=args)
            file_id = km_files.make_ours(conn, ids, today, local_iso(), author(), columns=columns)
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km?tab=schedule")
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, файл не сформирован. Нажмите ещё раз.")
            return redirect("/orders/km?tab=schedule")
        flash("Файл на списание сформирован: проверьте предпросмотр, «Скачать», отправьте MIM и нажмите «Отправил».", "ok")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/edited", methods=["POST"])
    @login_required
    def orders_km_edited_upload():
        """«Загрузить исправленный ответ» (km_edited, the owner 2026-12-09): kept, then its preview."""
        upload = request.files.get("file")
        data = upload.read(km_files.FILE_MAX + 1) if upload else b""
        name = (upload.filename or "") if upload else ""
        parent = _int(request.form.get("parent"))
        back = "/orders/km/files/%d" % parent if parent else "/orders/km?tab=files"
        if not name.lower().endswith(".xlsx") or len(data) > km_files.FILE_MAX:
            flash("Нужен файл .xlsx до %d МБ." % (km_files.FILE_MAX // (1024 * 1024)) if data else "Выберите файл .xlsx.")
            return redirect(back)
        conn = get_conn()
        try:
            file_id = km_edited.store(conn, data, name, parent, _day_form(request.form.get("day")), local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
            return redirect(back)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, файл не загружен. Нажмите ещё раз.")
            return redirect(back)
        return redirect("/orders/km/files/%d/edited" % file_id)

    @app.route("/orders/km/files/<int:file_id>/edited")
    @login_required
    def orders_km_edited_page(file_id):
        if not has_right(LOOK):
            abort(403)
        conn = get_conn()
        f = _file_or_404(conn, file_id)
        if f["kind"] != km_files.EDITED or f["status"] != km_files.DRAFT:
            return redirect("/orders/km/files/%d" % file_id)
        got = km_files.file_data(conn, file_id, source=True)
        if not got:
            flash("Файл исправленного ответа больше не хранится — загрузите его заново.")
            return redirect("/orders/km?tab=files")
        parent = km_files.get_file(conn, f["summary"]["parent"]) if f["summary"].get("parent") else None
        try:
            plan = km_edited.plan(conn, got[1], local_now().date(), parent, _int(request.args.get("col")), f["file_day"])
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km?tab=files")
        return render_template("orders_km_edited.html", f=f, plan=plan, parent=parent)

    @app.route("/orders/km/files/<int:file_id>/edited", methods=["POST"])
    @login_required
    def orders_km_edited_confirm(file_id):
        """«Подтвердить и отметить»: the ticked orders marked as «Отправил» does (km_files.send)."""
        conn = get_conn()
        ids = [i for i in (_int(v) for v in request.form.getlist("order")) if i]
        try:
            done = km_edited.confirm(conn, file_id, ids, request.form.get("extra", ""), _int(request.form.get("col")) or 0,
                                     local_now().date(), local_now().date().isoformat(), local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km/files/%d/edited" % file_id)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не отмечено. Нажмите ещё раз.")
            return redirect("/orders/km/files/%d/edited" % file_id)
        flash("Исправленный ответ подтверждён: отмечено %d, уже было отмечено %d." % (done["marked"], done["kept"]), "ok")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/answer", methods=["POST"])
    @login_required
    def orders_km_answer_upload():
        """«Загрузить файл MIM»: the answer at once, or the form of the columns when they are not found."""
        upload = request.files.get("file")
        data = upload.read(km_files.FILE_MAX + 1) if upload else b""
        name = (upload.filename or "") if upload else ""
        if not name.lower().endswith(".xlsx"):
            flash("Нужен файл .xlsx от MIM." if data else "Выберите файл .xlsx от MIM.")
            return redirect("/orders/km?tab=files")
        day = request.form.get("day", "").strip()
        day = day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""
        conn = get_conn()
        try:
            file_id = km_files.upload(conn, data, name, day, request.form.get("who", ""), local_now().date(), local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km?tab=files")
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, файл не загружен. Нажмите ещё раз.")
            return redirect("/orders/km?tab=files")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/files/<int:file_id>")
    @login_required
    def orders_km_file_page(file_id):
        if not has_right(LOOK):
            abort(403)
        conn = get_conn()
        f = _file_or_404(conn, file_id)
        if f["kind"] == km_files.EDITED and f["status"] == km_files.DRAFT:
            return redirect("/orders/km/files/%d/edited" % file_id)
        sheets = []
        if f["status"] == km_files.DRAFT:
            got = km_files.file_data(conn, file_id, source=True)
            try:
                sheets = km_files.glance(got[1]) if got else []
            except km_files.FileError as err:
                flash(str(err))
        lines = f["summary"].get("lines") or []
        ids = [o["id"] for o in f["orders"]] + [i for line in lines for i in line.get("ids") or []]
        repeat = km_files.repeats(km_files.list_files(conn, limit=500)).get(f["id"])
        peek = None
        if f["status"] not in (km_files.DRAFT, km_files.DELETED):
            got = km_files.file_data(conn, file_id)
            try:
                peek = km_files.peek(got[1], layout=f["summary"].get("layout") if f["kind"] == km_files.ANSWER else None) if got else None
            except km_files.FileError:
                peek = None
        return render_template("orders_km_file.html", f=f, sheets=sheets, lines=lines, totals=f["summary"].get("totals") or {},
                               marks=km_files.marks_of(conn, ids) if f["status"] != km_files.SENT else {}, repeat=repeat, peek=peek,
                               repeat_no=km_files.numbers(conn).get(repeat) if repeat else None,
                               numbers={o["id"]: o.get("number") for o in f["orders"]})

    @app.route("/orders/km/files/<int:file_id>/layout", methods=["POST"])
    @login_required
    def orders_km_file_layout(file_id):
        """The columns of the file of MIM chosen by hand."""
        conn = get_conn()
        f = _file_or_404(conn, file_id)
        got = km_files.file_data(conn, file_id, source=True)
        try:
            if f["kind"] != km_files.ANSWER or not got:
                raise km_files.FileError("У этого файла нет файла MIM.")
            layout = km_files.layout_from(request.form, [s["sheet"] for s in km_files.glance(got[1], rows=1)])
            km_files.answer(conn, file_id, layout, local_now().date(), local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        return redirect("/orders/km/files/%d" % file_id)

    def _send_file(file_id, source):
        if not has_right(LOOK):
            abort(403)
        got = km_files.file_data(get_conn(), file_id, source=source)
        if not got:
            abort(404)
        resp = app.response_class(got[1], mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        name = ("mim-%d.xlsx" % file_id) if source else got[0]
        resp.headers["Content-Disposition"] = 'attachment; filename="%s"' % re.sub(r"[^A-Za-z0-9._-]", "_", name)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/orders/km/files/<int:file_id>/download.xlsx")
    @login_required
    def orders_km_file_download(file_id):
        return _send_file(file_id, False)

    @app.route("/orders/km/files/<int:file_id>/source.xlsx")
    @login_required
    def orders_km_file_source(file_id):
        return _send_file(file_id, True)

    @app.route("/orders/km/files/<int:file_id>/sent", methods=["POST"])
    @login_required
    def orders_km_file_sent(file_id):
        """«Отправил»: first «было → станет» (what gets the mark, what was marked, the lines «Списать» in doubt); «confirm=yes» of that page marks the
        orders the file gives as «Списать» with today."""
        conn = get_conn()
        f = _file_or_404(conn, file_id)
        if request.form.get("confirm") != "yes":
            if f["status"] != km_files.NEW:
                flash("Файл уже отмечен отправленным." if f["status"] == km_files.SENT else "Этот файл отправить нельзя.")
                return redirect("/orders/km/files/%d" % file_id)
            try:
                plan = km_files.send_preview(conn, file_id, local_now().date(), local_iso(), author())
            except km_files.FileError as err:
                flash(str(err))
                return redirect("/orders/km/files/%d" % file_id)
            return render_template("orders_km_send.html", plan=plan)
        try:
            got = km_files.send(conn, file_id, local_now().date().isoformat(), local_iso(), author(), seen=request.form.get("v", ""))
        except km_files.FileError as err:
            flash(str(err))
        except sqlite3.Error:
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            doubt = len((f["summary"].get("totals") or {}).get("mismatch") or [])
            flash("Файл отмечен отправленным. Отмечено: %d, уже было отмечено (дата не менялась): %d%s%s."
                  % (got["marked"], got["kept"], ", не проданы: %d" % got["unsold"] if got["unsold"] else "",
                     ", строк с расхождением (не отмечены, решите вручную): %d" % doubt if doubt else ""), "ok")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/files/<int:file_id>/unsend", methods=["POST"])
    @login_required
    def orders_km_file_unsend(file_id):
        """«Отменить отправку»: only the marks this sending put are taken off."""
        conn = get_conn()
        _file_or_404(conn, file_id)
        try:
            got = km_files.unsend(conn, file_id, local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
        except sqlite3.Error:
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash("Отправка отменена. Снята отметка: %d; не тронуты (дата менялась или заказ в другом отправленном файле): %d."
                  % (got["removed"], got["kept"] + got["passed"]), "ok")
        return redirect("/orders/km/files/%d" % file_id)

    @app.route("/orders/km/files/<int:file_id>/delete", methods=["POST"])
    @login_required
    def orders_km_file_delete(file_id):
        """«Удалить» a file not sent; a file sent — first «Отменить отправку»."""
        conn = get_conn()
        _file_or_404(conn, file_id)
        try:
            km_files.delete(conn, file_id, local_iso(), author())
        except km_files.FileError as err:
            flash(str(err))
            return redirect("/orders/km/files/%d" % file_id)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
            return redirect("/orders/km/files/%d" % file_id)
        flash("Файл удалён. Запись осталась в «Истории».", "ok")
        return redirect("/orders/km?tab=files")

    # ---- «Расписание и отправка» (km_auto, stage 3) ------------------------------------------------------------------------------------

    def _schedule_do(do):
        conn = get_conn()
        try:
            text = do(conn)
        except km_auto.AutoError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash(text, "ok")
        return redirect("/orders/km?tab=schedule")

    @app.route("/orders/km/schedule/add", methods=["POST"])
    @login_required
    def orders_km_schedule_add():
        return _schedule_do(lambda conn: km_auto.add_schedule(conn, request.form.get("weekday"), request.form.get("at"), local_iso(), author())
                            and "Расписание добавлено.")

    @app.route("/orders/km/schedule/<int:sid>/toggle", methods=["POST"])
    @login_required
    def orders_km_schedule_toggle(sid):
        return _schedule_do(lambda conn: "Расписание включено." if km_auto.toggle_schedule(conn, sid, local_iso(), author()) else "Расписание выключено.")

    @app.route("/orders/km/schedule/<int:sid>/delete", methods=["POST"])
    @login_required
    def orders_km_schedule_delete(sid):
        return _schedule_do(lambda conn: km_auto.delete_schedule(conn, sid, local_iso(), author()) or "Расписание удалено.")

    @app.route("/orders/km/settings", methods=["POST"])
    @login_required
    def orders_km_settings():
        return _schedule_do(lambda conn: km_auto.save_settings(conn, request.form, local_iso(), author()) and "Настройки сохранены.")

    @app.route("/orders/km/brands", methods=["POST"])
    @login_required
    def orders_km_brands():
        return _schedule_do(lambda conn: km_auto.save_brands(conn, request.form.get("brands", ""), local_iso(), author()) is not None
                            and "Написания брендов сохранены.")

    @app.route("/orders/km/columns", methods=["POST"])
    @login_required
    def orders_km_columns():
        return _schedule_do(lambda conn: km_auto.save_columns(conn, request.form, local_iso(), author()) and "Колонки файла сохранены.")

    @app.route("/orders/km/mail", methods=["POST"])
    @login_required
    def orders_km_mail():
        return _schedule_do(lambda conn: km_auto.save_mail(conn, request.form, local_iso(), author()) and "Почта и шаблон письма сохранены.")
