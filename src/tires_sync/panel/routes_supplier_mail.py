"""«Письма поставщику» (supplier_mail; the clock: «Подключения → Почта» UTC as the other connections, the letters and templates Moscow, the owner 2026-12-08): «Подключения → Почта» (the administrator: the right «connections»),
«Настройки заказов → Письма поставщику» (the templates), «Написать поставщику» of the order's card, «Отправить файл письмом» of
«Списание КМ → файл», the list «Письма поставщику» with «Повторить». Write and send: the owner and the partner (the right «supplier»);
a point never. No letter goes by itself."""
from __future__ import annotations

import sqlite3

from flask import abort, flash, redirect, render_template, request

from .. import connections, mail_book as book, orders, supplier_mail as mail
from ..secretbox import SecretKeyError
from .common import author, current_user, get_conn, has_right, login_required, now_iso
from .routes_orders import card_or_404, local_iso

NO_KEY = "Мастер-ключ недоступен: пароль не сохраняется и не читается."


def _may_send() -> bool:
    return current_user()["role"] != "point" and has_right("supplier")


def _need_send() -> None:
    if not _may_send():
        abort(403)


def _mark_text(got: dict) -> str:
    """The words of «Отправил» after a letter with a KM file (the owner 2026-12-09: the file gets it by itself)."""
    if got.get("marked"):
        return "Файл отмечен «Отправил»: отметку получили %d заказов, уже были отмечены — %d." % (got["marked"]["marked"], got["marked"]["kept"])
    if got.get("mark_error"):
        return "Но «Отправил» не поставлено: %s" % got["mark_error"]
    return ""


def register(app) -> None:
    def box():
        return app.config.get("SECRET_BOX")

    # ---- «Подключения → Почта»: the boxes, the book of recipients, the defaults of each section (mail_book) ------------------------------
    @app.route("/connections/mail")
    @login_required
    def connections_mail_page():
        from .routes_connections import connection_tabs
        conn = get_conn()
        boxes = [dict(s, updated=book.secret_updated(conn, s["id"]), check=connections.get_check(conn, book.SENDER_KIND, s["id"]))
                 for s in book.senders(conn)]
        return render_template("conn_mail.html", tabs=connection_tabs(conn, "mail"), box_ok=box() is not None, boxes=boxes,
                               people=book.recipients(conn), roles=book.ROLES, purposes=book.PURPOSES,
                               picks={p: book.pick_view(conn, p) for p in book.PURPOSES},
                               ready={p: book.defaults_text(conn, p) for p in book.PURPOSES}, host="%s:%d" % (mail.HOST, mail.PORT))

    def _book_do(do, ok_text, anchor=""):
        conn = get_conn()
        try:
            do(conn)
        except book.BookError as err:
            conn.rollback()
            flash(str(err))
        except SecretKeyError:
            conn.rollback()
            flash(NO_KEY)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash(ok_text, "ok")
        return redirect("/connections/mail" + anchor)

    @app.route("/connections/mail/senders", methods=["POST"])
    @login_required
    def connections_mail_sender_add():
        return _book_do(lambda conn: book.add_sender(conn, box(), request.form, now_iso(), author()), "Ящик добавлен.", "#senders")

    @app.route("/connections/mail/senders/<int:sender_id>", methods=["POST"])
    @login_required
    def connections_mail_sender_save(sender_id):
        return _book_do(lambda conn: book.save_sender(conn, box(), sender_id, request.form, now_iso(), author()), "Ящик сохранён.", "#senders")

    @app.route("/connections/mail/senders/<int:sender_id>/switch", methods=["POST"])
    @login_required
    def connections_mail_sender_switch(sender_id):
        on = request.form.get("on") == "1"
        return _book_do(lambda conn: book.switch_sender(conn, sender_id, on, now_iso(), author()),
                        "Ящик включён." if on else "Ящик выключен: с него письма не уходят.", "#senders")

    @app.route("/connections/mail/senders/<int:sender_id>/forget", methods=["POST"])
    @login_required
    def connections_mail_forget(sender_id):
        return _book_do(lambda conn: book.forget_password(conn, sender_id, now_iso(), author()),
                        "Пароль приложения удалён: с этого ящика письма не уходят, пока не впишете новый.", "#senders")

    @app.route("/connections/mail/senders/<int:sender_id>/check", methods=["POST"])
    @login_required
    def connections_mail_check(sender_id):
        conn = get_conn()
        if book.sender(conn, sender_id) is None:
            abort(404)
        if not connections.check_allowed(conn, book.SENDER_KIND, sender_id, now_iso()):
            flash("Проверку можно запускать не чаще раза в 10 секунд.")
            return redirect("/connections/mail#senders")
        try:
            text = mail.check(conn, box(), sender_id)
        except mail.MailError as err:
            connections.record_check(conn, book.SENDER_KIND, sender_id, False, str(err), now_iso())
        else:
            connections.record_check(conn, book.SENDER_KIND, sender_id, True, text, now_iso())
        return redirect("/connections/mail#senders")

    @app.route("/connections/mail/recipients", methods=["POST"])
    @login_required
    def connections_mail_recipient_add():
        return _book_do(lambda conn: book.save_recipient(conn, request.form, now_iso(), author()), "Адресат добавлен.", "#people")

    @app.route("/connections/mail/recipients/<int:recipient_id>", methods=["POST"])
    @login_required
    def connections_mail_recipient_save(recipient_id):
        return _book_do(lambda conn: book.save_recipient(conn, request.form, now_iso(), author(), recipient_id), "Адресат сохранён.", "#people")

    @app.route("/connections/mail/recipients/<int:recipient_id>/switch", methods=["POST"])
    @login_required
    def connections_mail_recipient_switch(recipient_id):
        on = request.form.get("on") == "1"
        return _book_do(lambda conn: book.switch_recipient(conn, recipient_id, on, now_iso(), author()),
                        "Адресат включён." if on else "Адресат выключен: в списках выбора его нет.", "#people")

    @app.route("/connections/mail/defaults", methods=["POST"])
    @login_required
    def connections_mail_defaults():
        purpose = request.form.get("purpose", "")
        return _book_do(lambda conn: book.save_defaults(conn, purpose, request.form, now_iso(), author()),
                        "Значения по умолчанию сохранены.", "#defaults")

    # ---- «Настройки заказов → Письма поставщику» --------------------------------------------------------------------------------------
    # «Работа с поставщиком → Шаблоны» (2026-12-24; the former address /orders/templates/supplier leads here, its forms still post there)
    @app.route("/orders/templates/supplier")
    @login_required
    def supplier_mail_templates_old():
        return redirect("/supplier/templates" + ("?" + request.query_string.decode("ascii", "ignore") if request.query_string else ""))

    @app.route("/supplier/templates")
    @login_required
    def supplier_mail_templates_page():
        _need_send()
        conn = get_conn()
        return render_template("orders_supplier_mail.html", items=mail.listing(conn), variables=mail.VARIABLES, returns_vars=mail.RETURNS_VARS,
                               lacking=mail.lacking(conn), name_max=mail.NAME_MAX)

    def _template_do(do, ok_text):
        key = request.form.get("key", "")
        try:
            changed = do(get_conn(), key)
        except mail.MailError as err:
            flash(str(err))
        except sqlite3.Error:
            get_conn().rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.")
        else:
            flash(ok_text if changed else "Ничего не изменилось.", "ok")
        return redirect("/supplier/templates#m-%s" % (key if key.isascii() and key.isalnum() else ""))

    @app.route("/supplier/templates", methods=["POST"])
    @app.route("/orders/templates/supplier", methods=["POST"])
    @login_required
    def supplier_mail_template_save():
        f = request.form
        return _template_do(lambda conn, key: mail.save_template(conn, key, f.get("subject"), f.get("body"), local_iso(), author(),
                                                                 name=f.get("name") if "name" in f else None), "Шаблон письма сохранён.")

    @app.route("/supplier/templates/reset", methods=["POST"])
    @app.route("/orders/templates/supplier/reset", methods=["POST"])
    @login_required
    def supplier_mail_template_reset():
        return _template_do(lambda conn, key: mail.reset_template(conn, key, local_iso(), author()), "Вернули исходный текст.")

    @app.route("/supplier/templates/new", methods=["POST"])
    @login_required
    def supplier_mail_template_new():
        f = request.form
        try:
            key = mail.create_template(get_conn(), f.get("name"), f.get("subject"), f.get("body"), f.get("on") == "1", local_iso(), author())
        except mail.MailError as err:
            flash(str(err), "error")
            return redirect("/supplier/templates#new")
        except sqlite3.Error:
            get_conn().rollback()
            flash("База была занята, шаблон не создан. Нажмите ещё раз.", "error")
            return redirect("/supplier/templates#new")
        flash("Шаблон создан. Он есть в карточке заказа («Написать поставщику») и в «Тик-Так» (действие «Письмо поставщику»).", "ok")
        return redirect("/supplier/templates#m-%s" % key)

    @app.route("/supplier/templates/delete", methods=["POST"])
    @login_required
    def supplier_mail_template_delete():
        key = request.form.get("key", "")
        try:
            mail.delete_template(get_conn(), key, local_iso(), author())
        except mail.MailError as err:
            flash(str(err), "error")
            return redirect("/supplier/templates#m-%s" % (key if key.isascii() and key.isalnum() else ""))
        except sqlite3.Error:
            get_conn().rollback()
            flash("База была занята, ничего не изменено. Нажмите ещё раз.", "error")
            return redirect("/supplier/templates")
        flash("Шаблон удалён. Отправленные письма и автодействия сохранили его название; автодействие с ним больше не отправит письмо.", "ok")
        return redirect("/supplier/templates")

    @app.route("/supplier/templates/switch", methods=["POST"])
    @app.route("/orders/templates/supplier/switch", methods=["POST"])
    @login_required
    def supplier_mail_template_switch():
        on = request.form.get("on") == "1"
        return _template_do(lambda conn, key: mail.switch(conn, key, on, local_iso(), author()),
                            "Шаблон включён." if on else "Шаблон выключен: такие письма не отправляются.")

    # ---- «Написать поставщику» of the order ------------------------------------------------------------------------------------------
    @app.route("/orders/<int:card_id>/mim-mail")
    @login_required
    def order_supplier_mail_page(card_id):
        _need_send()
        conn = get_conn()
        card = card_or_404(conn, card_id)
        key = request.args.get("t", "order")
        key = key if mail.is_order_template(conn, key) else "order"
        got = mail.draft(conn, key, card, local_iso())
        return render_template("supplier_mail_send.html", c=card, key=key, items=mail.order_listing(conn), d=got, group=None,
                               pick=book.pick_view(conn, "order", use=book.use_of(key), point_id=card.get("point_id")),
                               lacking=mail.lacking(conn, "order", book.use_of(key), card.get("point_id")), action="/orders/%d/mim-mail" % card_id, back="/orders/%d" % card_id,
                               sent=mail.listing_mails(conn, order_id=card_id, limit=20), km=None)

    @app.route("/orders/<int:card_id>/mim-mail", methods=["POST"])
    @login_required
    def order_supplier_mail_send(card_id):
        _need_send()
        conn = get_conn()
        card = card_or_404(conn, card_id)
        f = request.form
        key = f.get("key", "")
        if not mail.is_order_template(conn, key):            # only the order's templates here (the KM letter: from its file)
            flash("Такого шаблона письма нет.")
            return redirect("/orders/%d/mim-mail" % card_id)
        try:
            got = mail.send(conn, box(), key=key, subject=f.get("subject"), body=f.get("body"), now=local_iso(), author=author(), purpose="order",
                            form=f, order_id=card_id, point_id=card.get("point_id"))
        except mail.MailError as err:
            flash(str(err))
            return redirect("/orders/%d/mim-mail?t=%s" % (card_id, key))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята: письмо не отправлено. Нажмите ещё раз.")
            return redirect("/orders/%d/mim-mail" % card_id)
        flash("Письмо поставщику отправлено." if got["ok"] else "Письмо не отправлено: %s Оно сохранено в «Письма поставщику», "
              "его можно повторить." % got["error"], "ok" if got["ok"] else "error")
        return redirect("/orders/%d" % card_id)

    # ---- «Списание КМ → файл» → «Отправить файл письмом» ------------------------------------------------------------------------------
    @app.route("/orders/km/files/<int:file_id>/mail")
    @login_required
    def orders_km_file_mail_page(file_id):
        _need_send()
        conn = get_conn()
        try:
            km = mail.km_draft(conn, file_id)
        except mail.MailError as err:
            flash(str(err))
            return redirect("/orders/km?tab=files")
        return render_template("supplier_mail_send.html", c=None, key=mail.KM, items=[], group=None, d={"subject": km["subject"], "body": km["body"],
                               "missing": [], "template": mail.template(conn, mail.KM)}, pick=book.pick_view(conn, "km", use="km"), lacking=mail.lacking(conn, "km", "km"),
                               action="/orders/km/files/%d/mail" % file_id, back="/orders/km/files/%d" % file_id, km=km,
                               sent=[m for m in mail.listing_mails(conn, limit=300) if m["km_file_id"] == file_id][:20])

    @app.route("/orders/km/files/<int:file_id>/mail", methods=["POST"])
    @login_required
    def orders_km_file_mail(file_id):
        _need_send()
        conn = get_conn()
        try:
            got = mail.send_km_file(conn, box(), file_id, local_iso(), author(), form=request.form, subject=request.form.get("subject"),
                                    body=request.form.get("body"))
        except mail.MailError as err:
            flash(str(err))
            return redirect("/orders/km/files/%d/mail" % file_id)
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята: письмо не отправлено. Нажмите ещё раз.")
            return redirect("/orders/km/files/%d/mail" % file_id)
        if not got["ok"]:
            flash("Письмо не отправлено: %s Его можно повторить в «Письма поставщику»." % got["error"], "error")
        else:
            flash("Письмо с файлом отправлено на %s. %s" % (got["to"], _mark_text(got)), "ok" if not got["mark_error"] else "error")
        return redirect("/orders/km/files/%d" % file_id)

    # ---- «Письма поставщику» ---------------------------------------------------------------------------------------------------------
    @app.route("/supplier-mail")
    @login_required
    def supplier_mails_old():                               # the former address (2026-12-24): «Работа с поставщиком → Письма»
        return redirect("/supplier/mail" + ("?" + request.query_string.decode("ascii", "ignore") if request.query_string else ""))

    @app.route("/supplier/mail")
    @login_required
    def supplier_mails_page():
        _need_send()
        conn = get_conn()
        status = request.args.get("st", "")
        status = status if status in mail.STATUS_NAMES else ""
        return render_template("supplier_mails.html", mails=mail.listing_mails(conn, status=status), st=status, statuses=mail.STATUS_NAMES,
                               errors=mail.errors_count(conn), lacking=mail.lacking(conn))

    @app.route("/supplier/mail/<int:mail_id>/retry", methods=["POST"])
    @app.route("/supplier-mail/<int:mail_id>/retry", methods=["POST"])
    @login_required
    def supplier_mail_retry(mail_id):
        _need_send()
        conn = get_conn()
        try:
            got = mail.retry(conn, box(), mail_id, local_iso(), author())
        except mail.MailError as err:
            flash(str(err))
        except sqlite3.Error:
            conn.rollback()
            flash("База была занята: письмо не отправлено. Нажмите ещё раз.")
        else:
            flash(("Письмо отправлено. " + _mark_text(got)).strip() if got["ok"] else "Снова не отправлено: %s" % got["error"],
                  "ok" if got["ok"] and not got["mark_error"] else "error")
        return redirect("/supplier/mail")
