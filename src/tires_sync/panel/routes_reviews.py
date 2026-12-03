"""«Отзывы» (the owner 2026-12-01, avito_reviews, review_ask): the owner and the partner. The page is in «analytics» (the owner and the
partner see it), the writes in «orders» with the right «supplier» (exactly those two), and each view checks the role itself as well.
«Автозапрос отзывов» is the owner's own switch (messages to clients), as «Автоотправка предложений из листа ожидания»."""
from __future__ import annotations

from urllib.parse import urlencode

from flask import abort, current_app, flash, redirect, render_template, request

from .. import avito_reviews as reviews, connections, review_ask
from ..avito import AvitoClient
from ..secretbox import SecretKeyError
from ..transport import urllib_transport
from .common import author, current_user, get_conn, login_required
from .routes_orders import local_iso

BACK = "/reviews"
UNKNOWN = "Не удалось проверить, дошёл ли ответ до Авито (нет связи или ключи не читаются): нажмите «Обновить» и посмотрите отзыв, прежде чем отвечать снова."


def _who() -> None:
    if current_user()["role"] not in reviews.EDITORS:
        abort(403)


def _int(value):
    try:
        return int(str(value).strip().lstrip("№"))
    except (TypeError, ValueError):
        return None


def _client(conn, account_id: int, write: bool = False) -> AvitoClient:
    box = current_app.config.get("SECRET_BOX")
    if box is None:
        raise reviews.ReviewError("Мастер-ключ недоступен: ключи Авито не расшифровать.")
    client_id = connections.get_secret(conn, box, "avito", account_id, "client_id")
    client_secret = connections.get_secret(conn, box, "avito", account_id, "client_secret")
    if not client_id or not client_secret:
        raise reviews.ReviewError("У аккаунта не заданы ключи Авито.")
    return AvitoClient(client_id, client_secret, http=current_app.config.get("AVITO_HTTP") or urllib_transport, allow_write=write)


TABS = ("reviews", "settings", "templates")
PER_PAGE = 30
SCORES = ("5", "4", "3", "2", "1", "bad")


def _back(default: str, anchor: str = "") -> str:
    """Where a press goes back to (2026-12-03): the same tab, filter and page of «Отзывы» it was made on (the form's «back»), else `default`."""
    raw = str(request.form.get("back") or "")
    ok = (raw == BACK or raw.startswith(BACK + "?")) and not any(ch in raw for ch in "#\\\r\n") and "//" not in raw
    return (raw if ok else default) + anchor


def _filters(args, loaded: list) -> dict:
    acc = _int(args.get("acc"))
    return {"acc": acc if acc in loaded else None, "score": args.get("score") if args.get("score") in SCORES else "",
            "ans": args.get("ans") if args.get("ans") in ("no", "yes") else "", "link": args.get("link") if args.get("link") in ("no", "yes") else "",
            "q": str(args.get("q") or "").strip()[:100]}


def _day(value) -> str:
    """«2026-12-02T14:05:00» -> «02.12.2026»."""
    text = str(value or "")
    return "%s.%s.%s" % (text[8:10], text[5:7], text[:4]) if len(text) >= 10 and text[4] == "-" else text


def register(app):
    @app.route("/reviews")
    @login_required
    def reviews_page():
        """«Отзывы» (2026-12-03, «топорно» → удобно): cards of the accounts on top; the tabs «Отзывы» (filters, pages of 30, newest first),
        «Настройки» (the switches of the accounts, the request for a review), «Шаблоны ответов»."""
        _who()
        conn = get_conn()
        tab = request.args.get("tab") if request.args.get("tab") in TABS else "reviews"
        accounts = []
        for account in connections.list_accounts(conn):
            flags = reviews.account_flags(conn, account["id"])
            accounts.append({"id": account["id"], "name": account["name"], "flags": flags, "rating": reviews.rating(conn, account["id"]),
                             "counts": reviews.counts(conn, account["id"]) if flags["load_on"] else {"total": 0, "unanswered": 0}})
        by_id = {a["id"]: a for a in accounts}
        loaded = [a["id"] for a in accounts if a["flags"]["load_on"]]
        flt = _filters(request.args, loaded)
        page = max(1, _int(request.args.get("page")) or 1)
        score = flt["score"] if flt["score"] == "bad" else (int(flt["score"]) if flt["score"] else None)
        answered, linked = {"yes": True, "no": False}.get(flt["ans"]), {"yes": True, "no": False}.get(flt["link"])

        def run(n: int):
            return reviews.find_reviews(conn, [flt["acc"]] if flt["acc"] else loaded, score=score, answered=answered, linked=linked,
                                        text=flt["q"], limit=PER_PAGE, offset=(n - 1) * PER_PAGE)
        found, total = run(page)
        pages = max(1, -(-total // PER_PAGE))
        if page > pages:                                                   # a page beyond the end (a filter narrowed the list): the last one
            page = pages
            found, total = run(page)
        for r in found:
            r["account_name"] = by_id[r["account_id"]]["name"]
            r["answer_on"] = by_id[r["account_id"]]["flags"]["answer_on"]
            r["day"] = _day(r["created_at"])
        keep = {k: v for k, v in (("acc", flt["acc"] or ""), ("score", flt["score"]), ("ans", flt["ans"]), ("link", flt["link"]), ("q", flt["q"])) if v}

        def link(n: int) -> str:
            return BACK + "?" + urlencode(dict(keep, page=n) if n > 1 else keep) if (keep or n > 1) else BACK
        back = request.full_path.rstrip("?")
        return render_template("reviews.html", tab=tab, accounts=accounts, loaded=loaded, flt=flt, found=found, total=total, page=page,
                               pages=pages, page_link=link, filtered=bool(keep), back=back, flag_names=reviews.FLAGS,
                               templates=reviews.templates(conn), ask=review_ask.settings(conn), ask_auto=review_ask.auto_on(conn),
                               owner=current_user()["role"] == "owner", max_answer=reviews.MAX_ANSWER)

    @app.route("/reviews/refresh", methods=["POST"])
    @login_required
    def reviews_refresh():
        """«Обновить»: the accounts with «Загружать отзывы» on (or the one asked) are read now."""
        _who()
        conn = get_conn()
        wanted = _int(request.form.get("account"))
        done, failed = 0, []
        for account_id in reviews.load_accounts(conn):
            if wanted is not None and account_id != wanted:
                continue
            try:
                got = reviews.sync_account(conn, _client(conn, account_id), account_id, local_iso())
            except reviews.ReviewError as err:
                got = {"error": str(err)}
            except SecretKeyError:
                got = {"error": "ключи аккаунта не читаются"}
            if got["error"]:
                failed.append("аккаунт %d: %s" % (account_id, got["error"]))
            else:
                done += 1
        if not done and not failed:
            flash("Загрузка отзывов не включена ни для одного аккаунта.", "error")
        if done:
            flash("Отзывы обновлены: аккаунтов %d." % done, "ok")
        for line in failed:
            flash("Не загружено — %s" % line, "error")
        return redirect(_back(BACK))

    @app.route("/reviews/account/<int:account_id>", methods=["POST"])
    @login_required
    def reviews_account_save(account_id):
        _who()
        conn = get_conn()
        if connections.get_account(conn, account_id) is None:
            abort(404)
        f = request.form
        changed = reviews.set_account_flags(conn, account_id, f.get("load_on") == "1", f.get("answer_on") == "1", f.get("ask_on") == "1",
                                            local_iso(), author())
        flash("Настройки аккаунта сохранены." if changed else "Настройки не менялись.", "ok")
        if f.get("ask_on") == "1" and f.get("load_on") != "1":
            flash(reviews.ASK_NEEDS_LOAD, "error")
        return redirect(_back(BACK + "?tab=settings", "#acc-%d" % account_id))

    @app.route("/reviews/<int:row_id>/answer", methods=["POST"])
    @login_required
    def reviews_answer(row_id):
        _who()
        conn = get_conn()
        try:
            review = reviews.get_review(conn, row_id)
            text = str(request.form.get("text") or "").strip()
            template_id = _int(request.form.get("template"))
            if not text and template_id is not None:
                text = next((t["body"] for t in reviews.templates(conn) if t["id"] == template_id), "")
            if not reviews.account_flags(conn, review["account_id"])["answer_on"]:
                raise reviews.ReviewError("Ответы на отзывы для этого аккаунта выключены.")
            reviews.answer(conn, _client(conn, review["account_id"], write=True), row_id, text, local_iso(), author())
            flash("Ответ отправлен на Авито (появится после проверки Авито).", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
            return redirect(_back(BACK))
        except (OSError, SecretKeyError):                              # a timeout too: the answer may have gone
            flash(UNKNOWN, "error")
        return redirect(_back(BACK, "#r-%d" % row_id))

    @app.route("/reviews/<int:row_id>/answer/delete", methods=["POST"])
    @login_required
    def reviews_answer_delete(row_id):
        _who()
        conn = get_conn()
        try:
            review = reviews.get_review(conn, row_id)
            if not reviews.account_flags(conn, review["account_id"])["answer_on"]:
                raise reviews.ReviewError("Ответы на отзывы для этого аккаунта выключены.")
            reviews.delete_answer(conn, _client(conn, review["account_id"], write=True), row_id, local_iso(), author())
            flash("Ответ удалён на Авито.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        except (OSError, SecretKeyError):
            flash(UNKNOWN.replace("дошёл ли ответ", "удалён ли ответ"), "error")
        return redirect(_back(BACK, "#r-%d" % row_id))

    @app.route("/reviews/<int:row_id>/link", methods=["POST"])
    @login_required
    def reviews_link(row_id):
        _who()
        conn = get_conn()
        raw = str(request.form.get("order_id") or "").strip()
        order_id = _int(raw)
        try:
            if raw and order_id is None:
                raise reviews.ReviewError("Номер заказа — число.")
            reviews.link(conn, row_id, order_id, local_iso(), author())
            flash("Отзыв привязан к заказу №%d." % order_id if order_id else "Привязка к заказу снята.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK, "#r-%d" % row_id))

    @app.route("/reviews/templates", methods=["POST"])
    @login_required
    def reviews_template_save():
        _who()
        conn = get_conn()
        try:
            reviews.save_template(conn, _int(request.form.get("id")), request.form.get("body"), local_iso(), author())
            flash("Шаблон ответа сохранён.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?tab=templates", "#templates"))

    @app.route("/reviews/templates/<int:template_id>/delete", methods=["POST"])
    @login_required
    def reviews_template_delete(template_id):
        _who()
        try:
            reviews.delete_template(get_conn(), template_id, local_iso(), author())
            flash("Шаблон ответа удалён.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?tab=templates", "#templates"))

    @app.route("/reviews/ask", methods=["POST"])
    @login_required
    def reviews_ask_settings():
        _who()
        f = request.form
        try:
            review_ask.set_settings(get_conn(), f.get("hours"), f.get("start"), f.get("end"), local_iso(), author())
            flash("Настройки просьбы об отзыве сохранены.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?tab=settings", "#ask"))

    @app.route("/reviews/ask/auto", methods=["POST"])
    @login_required
    def reviews_ask_auto():
        """«Автозапрос отзывов»: messages to clients, the owner's own switch (as the waitlist's)."""
        if current_user()["role"] != "owner":
            abort(403)
        on = request.form.get("on") == "1"
        changed = review_ask.set_auto(get_conn(), on, local_iso(), author())
        flash(("Автозапрос отзывов %s." % ("включён" if on else "выключен")) if changed else "Настройка не менялась.", "ok")
        return redirect(_back(BACK + "?tab=settings", "#ask"))
