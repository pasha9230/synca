"""«Отзывы» (the owner 2026-12-01, avito_reviews, yandex_reviews, review_ask): the owner and the partner. The page is in «analytics» (the
owner and the partner see it), the writes in «orders» with the right «supplier» (exactly those two), and each view checks the role itself.
«Автозапрос отзывов» is the owner's own switch (messages to clients), as «Автоотправка предложений из листа ожидания».

The page (the owner 2026-12-03, by the mock-up): three tabs — «Отзывы» (a sub-tab per Avito account and «Яндекс Карты»: the cards of the
numbers, the filters, pages of 30, «Верно»/«Не тот» one by one and many at once), «Попросить отзыв» («Не оставили» / «Запрошено», the press
«Попросить» with a window that shows the text), «Настройки» (the switches, the request, the templates of answers). Every POST goes back to
the tab, filter and page it was made on (the form's «back»)."""
from __future__ import annotations

import re
from urllib.parse import urlencode

from flask import abort, current_app, flash, redirect, render_template, request

from .. import avito_reviews as reviews, chats as chats_store, connections, message_texts, order_points, order_templates, orders, review_ask
from .. import yandex_reviews as yandex
from ..avito import AvitoClient
from ..secretbox import SecretKeyError
from ..transport import urllib_transport
from .. import reviews_export
from . import export_view
from .common import author, can, current_user, get_conn, login_required
from .routes_orders import local_iso

BACK = "/reviews"
UNKNOWN = "Не удалось проверить, дошёл ли ответ до Авито (нет связи или ключи не читаются): нажмите «Обновить» и посмотрите отзыв, прежде чем отвечать снова."
TABS = ("reviews", "ask", "settings")
PER_PAGE = 30
ASK_PER_PAGE = 50                                     # «Не оставили»: a page holds a full press (review_ask.MAX_MANUAL)
VIEWS = ("noans", "bad")
LINKS = ("confirmed", "possible", "none")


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


def _deliver(conn, stamp: str):
    """deliver(chat row, text, token) for a request of a person: chats.send_reply from the chat's account; None without the master key."""
    box = current_app.config.get("SECRET_BOX")
    if box is None:
        return None

    def deliver(chat_row, text, token):
        chat = chats_store.get_chat(conn, chat_row)
        client_id = connections.get_secret(conn, box, "avito", chat["account_id"], "client_id")
        client_secret = connections.get_secret(conn, box, "avito", chat["account_id"], "client_secret")
        if not client_id or not client_secret:
            raise chats_store.ChatError("У аккаунта не заданы ключи Авито.")
        client = AvitoClient(client_id, client_secret, http=current_app.config.get("AVITO_HTTP") or urllib_transport, allow_write=True)
        chats_store.send_reply(conn, client, chat_row, text, token, stamp, author())
    return deliver


def _back(default: str, anchor: str = "") -> str:
    """Where a press goes back to (2026-12-03): the same tab, filter and page of «Отзывы» it was made on (the form's «back»), else `default`."""
    raw = str(request.form.get("back") or "")
    ok = (raw == BACK or raw.startswith(BACK + "?")) and not any(ch in raw for ch in "#\\\r\n") and "//" not in raw
    return (raw if ok else default) + anchor


def _day(value) -> str:
    """«2026-12-02T14:05:00» -> «02.12.2026»."""
    text = str(value or "")
    return "%s.%s.%s" % (text[8:10], text[5:7], text[:4]) if len(text) >= 10 and text[4] == "-" else text


def _pages(total: int, page: int, per_page: int = PER_PAGE):
    pages = max(1, -(-total // per_page))
    return pages, min(page, pages)


def _date(value) -> str:
    """A day of a filter «YYYY-MM-DD», else ''."""
    text = str(value or "").strip()[:10]
    return text if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else ""


def _ids(name: str = "ids") -> list:
    return [i for i in (_int(v) for v in request.form.getlist(name)) if i is not None]


def register(app):
    @app.route("/reviews/export")
    @login_required
    def reviews_export_file():
        """«Выгрузить» (export_any, the owner 2026-12-10): the reviews of the source and the filters of the tab «Отзывы», every page."""
        _who()
        conn, args = get_conn(), request.args
        accounts = {a["id"]: a for a in connections.list_accounts(conn)}
        src = str(args.get("src") or "")
        view = args.get("view") if args.get("view") in VIEWS else ""
        link = args.get("link") if args.get("link") in LINKS else ""
        text = str(args.get("q") or "").strip()[:100]
        if src == "yandex":
            yandex.relink_all(conn)                                       # the links as the tab shows them
            found = reviews_export.yandex_rows(yandex.find(conn, _int(args.get("p")), view, link, text, 10 ** 6, 0)[0])
        else:
            loaded = [i for i in accounts if reviews.account_flags(conn, i)["load_on"]]
            account_id = int(src[1:]) if src[:1] == "a" and src[1:].isdigit() and int(src[1:]) in accounts else (loaded[0] if loaded else None)
            rows = reviews.find_reviews(conn, [account_id], score="bad" if view == "bad" else None, answered=False if view == "noans" else None,
                                        link=link, text=text, limit=10 ** 6)[0] if account_id and reviews.account_flags(conn, account_id)["load_on"] else []
            found = reviews_export.avito_rows(rows, accounts[account_id]["name"] if account_id else "")
        try:
            return export_view.send(reviews_export.SPEC, lambda fields: found)
        except ImportError:
            flash("Выгрузка в Excel недоступна: на сервере не установлена библиотека openpyxl. Выберите формат CSV.")
            return redirect(BACK)

    @app.route("/reviews")
    @login_required
    def reviews_page():
        _who()
        conn = get_conn()
        args, now = request.args, local_iso()
        tab = "settings" if args.get("tab") == "templates" else (args.get("tab") if args.get("tab") in TABS else "reviews")
        accounts = []
        for account in connections.list_accounts(conn):
            flags = reviews.account_flags(conn, account["id"])
            accounts.append({"id": account["id"], "name": account["name"], "flags": flags, "rating": reviews.rating(conn, account["id"]),
                             "counts": reviews.counts(conn, account["id"], now)})
        by_id = {a["id"]: a for a in accounts}
        loaded = [a["id"] for a in accounts if a["flags"]["load_on"]]
        sources = ["a%d" % a["id"] for a in accounts] + ["yandex"]
        default_src = "a%d" % loaded[0] if loaded else sources[0]
        src = args.get("src") if args.get("src") in sources else default_src
        flt = {"view": args.get("view") if args.get("view") in VIEWS else "", "link": args.get("link") if args.get("link") in LINKS else "",
               "q": str(args.get("q") or "").strip()[:100], "r": _int(args.get("r")), "p": _int(args.get("p"))}
        page = max(1, _int(args.get("page")) or 1)
        values = {"tab": tab, "accounts": accounts, "loaded": loaded, "src": src, "flt": flt, "now": now, "back": request.full_path.rstrip("?"),
                  "flag_names": reviews.FLAGS, "templates": reviews.templates(conn), "ask": review_ask.settings(conn),
                  "ask_auto": review_ask.auto_on(conn), "owner": current_user()["role"] == "owner", "max_answer": reviews.MAX_ANSWER,
                  "points": order_points.list_points(conn), "unanswered": sum(a["counts"]["unanswered"] for a in accounts if a["flags"]["load_on"])}
        keep = {k: v for k, v in (("src", src), ("view", flt["view"]), ("link", flt["link"]), ("q", flt["q"]),
                                  ("p", flt["p"] if src == "yandex" and flt["p"] else "")) if v}
        values["filtered"] = any((flt["view"], flt["link"], flt["q"], flt["r"], src == "yandex" and flt["p"]))
        values["page_link"] = lambda n: BACK + "?" + urlencode(dict(keep, page=n) if n > 1 else keep)
        values["filter_link"] = lambda **change: BACK + "?" + urlencode({k: v for k, v in dict(keep, **change).items() if v})
        if tab == "reviews" and src == "yandex":
            yandex.relink_all(conn)
        values["ya"] = yandex.stats(conn, now)
        values["unanswered"] += values["ya"]["all"]["unanswered"]
        if tab == "reviews" and src == "yandex":
            run = lambda n: yandex.find(conn, flt["p"], flt["view"], flt["link"], flt["q"], PER_PAGE, (n - 1) * PER_PAGE)    # noqa: E731
            found, total = run(page)
            if flt["r"]:                                                   # one review (a link from «Запрошено»)
                try:
                    found, total = [yandex.get(conn, flt["r"])], 1
                except reviews.ReviewError:
                    found, total = [], 0
            pages, fixed = _pages(total, page)
            if fixed != page:
                page = fixed
                found, total = run(page)
            for r in found:
                r["shown_day"] = _day(r["day"])
            values.update(found=found, total=total, page=page, pages=pages)
        elif tab == "reviews":
            account = by_id[int(src[1:])]
            values["account"] = account

            def run(n: int):
                if not account["flags"]["load_on"]:
                    return [], 0
                return reviews.find_reviews(conn, [account["id"]], score="bad" if flt["view"] == "bad" else None,
                                            answered=False if flt["view"] == "noans" else None, link=flt["link"], text=flt["q"],
                                            limit=PER_PAGE, offset=(n - 1) * PER_PAGE, row_id=flt["r"])
            found, total = run(page)
            pages, fixed = _pages(total, page)
            if fixed != page:
                page = fixed
                found, total = run(page)
            for r in found:
                r["day"] = _day(r["created_at"])
            values.update(found=found, total=total, page=page, pages=pages)
        elif tab == "ask":
            values["ask_list"] = "done" if args.get("list") == "done" else "not"
            asked = review_ask.requested(conn, now)
            for item in asked:
                item["day"] = item["at"][8:10] + "." + item["at"][5:7] + " " + item["at"][11:16] if item["at"] else ""
            every = review_ask.candidates(conn)                        # the whole base, whatever the switches (the owner 2026-12-15)
            since, until = _date(args.get("from")), _date(args.get("to"))
            period = [w for w in every if (not since or w["done_at"][:10] >= since) and (not until or w["done_at"][:10] <= until)]
            counts = {"all": len(period), "nochat": sum(1 for w in period if w["chat_row"] is None)}
            for w in period:
                if w["account_id"] is not None:
                    counts[w["account_id"]] = counts.get(w["account_id"], 0) + 1
            ask_src = str(args.get("asrc") or "")
            if ask_src[:1] == "a" and ask_src[1:].isdigit() and int(ask_src[1:]) in by_id:
                shown = [w for w in period if w["account_id"] == int(ask_src[1:])]
            elif ask_src == "nochat":
                shown = [w for w in period if w["chat_row"] is None]
            else:
                ask_src, shown = "", period
            ask_keep = {k: v for k, v in (("tab", "ask"), ("asrc", ask_src), ("from", since), ("to", until)) if v}
            pages, page = _pages(len(shown), page, ASK_PER_PAGE)
            waiting = shown[(page - 1) * ASK_PER_PAGE:page * ASK_PER_PAGE]
            people = {}
            if waiting:                                                    # «Профиль»: the client's card in CRM
                ids_ = [w["order_id"] for w in waiting]
                people = {r[0]: r[1] for r in conn.execute("SELECT order_id, client_id FROM client_order WHERE order_id IN (%s)"
                                                           % ",".join("?" * len(ids_)), ids_)}
            for item in waiting:
                item["day"] = _day(item["done_at"])
                item["call_day"] = _day(item["call_at"])[:5]
                item["client_id"] = people.get(item["order_id"])
            values.update(waiting=waiting, waiting_total=len(every), shown_total=len(shown), ask_counts=counts, ask_src=ask_src,
                          ask_from=since, ask_to=until, page=page, pages=pages, asked=asked,
                          ask_link=lambda **change: BACK + "?" + urlencode({k: v for k, v in dict(ask_keep, **change).items() if v}),
                          window_open=review_ask.window_open(conn, now), may_task=can("orders", "edit"),
                          next_window=review_ask.next_window(conn, now), max_manual=review_ask.MAX_MANUAL,
                          asked_counts={"got": sum(1 for a in asked if a["kind"] == "ok"),
                                        "wait": sum(1 for a in asked if a["state"].startswith("ждём")),
                                        "none": sum(1 for a in asked if a["state"].startswith("нет отзыва"))})
            chosen = [o for o in (_int(v) for v in args.getlist("o")) if o is not None]
            if args.get("confirm") and chosen:
                chosen_set = set(chosen)
                pick = [w for w in every if w["can"] and w["order_id"] in chosen_set][:review_ask.MAX_MANUAL]
                sample = ""
                if pick:
                    sample = order_templates.render(conn, orders.get_card(conn, pick[0]["order_id"]),
                                                    message_texts.body(conn, message_texts.REVIEW_ASK), now)[0]
                back_args = {k: v for k, v in args.items(multi=False) if k in ("asrc", "from", "to", "page") and v}
                values.update(confirm=pick, confirm_text=sample, confirm_dropped=len(set(chosen)) - len(pick),
                              confirm_back=BACK + "?" + urlencode(dict(tab="ask", **back_args)))
        ids = sorted({r["order_id"] for r in values.get("found", []) if r.get("order_id")})
        info = {}
        if ids:                                                            # «Похоже: заказ №N (имя, выдан ДД.ММ)»
            for order_id, client, entered, mim in conn.execute("SELECT id, client_name, entered_at, webmim_number FROM order_card WHERE id IN (%s)"
                                                               % ",".join("?" * len(ids)), ids):
                info[order_id] = {"client": client, "day": entered[8:10] + "." + entered[5:7] if entered else "", "mim": mim}
        values["order_info"] = info
        if tab == "reviews":
            values["xport"] = export_view.window(reviews_export.SPEC, BACK + "/export", list(keep.items()))
        return render_template("reviews.html", **values)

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

    @app.route("/reviews/accounts", methods=["POST"])
    @login_required
    def reviews_accounts_save():
        """The whole table of accounts at once (the owner 2026-12-04: a «Сохранить» in every row is clumsy for many). A tick saves by
        itself (the page's script sends only that row, X-Requested-With: fetch → JSON); «всем»/«никому» of a column (`all` =
        «load_on:1») sets that one switch on every account and keeps the others as saved (a stale page never rolls them back);
        without the script — the one «Сохранить всё» (the whole table as shown)."""
        _who()
        conn = get_conn()
        f = request.form
        names = list(reviews.FLAGS)
        col, _, val = str(f.get("all") or "").partition(":")
        known = {a["id"] for a in connections.list_accounts(conn)}
        now, who, changed, rows = local_iso(), author(), 0, {}
        for raw in f.getlist("ids"):
            account_id = _int(raw)
            if account_id is None or account_id not in known or account_id in rows:
                continue
            if col in names:
                flags = {k: reviews.account_flags(conn, account_id)[k] for k in names}
                flags[col] = val == "1"
            else:
                flags = {k: f.get("%s-%d" % (k, account_id)) == "1" for k in names}
            if reviews.set_account_flags(conn, account_id, flags["load_on"], flags["answer_on"], flags["ask_on"], now, who):
                changed += 1
            rows[account_id] = flags
        warn = sorted(a for a, fl in rows.items() if fl["ask_on"] and not fl["load_on"])
        if request.headers.get("X-Requested-With") == "fetch":
            return {"ok": True, "changed": changed, "needs_load": warn,
                    "flags": {str(a): reviews.account_flags(conn, a) for a in rows}}
        flash("Сохранено: аккаунтов изменено — %d." % changed if changed else "Настройки не менялись.", "ok")
        if warn:
            flash(reviews.ASK_NEEDS_LOAD, "error")
        return redirect(BACK + "?tab=settings#accounts")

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
        return redirect(_back(BACK + "?tab=settings", "#templates"))

    @app.route("/reviews/templates/<int:template_id>/delete", methods=["POST"])
    @login_required
    def reviews_template_delete(template_id):
        _who()
        try:
            reviews.delete_template(get_conn(), template_id, local_iso(), author())
            flash("Шаблон ответа удалён.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?tab=settings", "#templates"))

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

    @app.route("/reviews/links", methods=["POST"])
    @login_required
    def reviews_links():
        """«Верно» / «Не тот» of one review or of the ticked ones (Avito or Yandex Maps): the journal of each order gets its line."""
        _who()
        source = request.form.get("source") if request.form.get("source") in reviews.TABLES else "avito"
        action = request.form.get("action")
        ids = _ids()
        try:
            if not ids:
                raise reviews.ReviewError("Отметьте отзывы галочками.")
            changed = reviews.set_links(get_conn(), source, ids, action, local_iso(), author())
            word = "подтверждена" if action == "confirm" else "снята"
            flash("Привязка %s: отзывов %d." % (word, changed) if changed else "Нечего менять: у выбранных отзывов нет такой привязки.",
                  "ok" if changed else "error")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        anchor = "#%s-%d" % ("y" if source == "yandex" else "r", ids[0]) if len(ids) == 1 else ""
        return redirect(_back(BACK, anchor))

    @app.route("/reviews/yandex", methods=["POST"])
    @login_required
    def reviews_yandex_add():
        _who()
        try:
            review_id = yandex.add(get_conn(), request.form, local_iso(), author())
            flash("Отзыв с Яндекс Карт добавлен.", "ok")
            return redirect(_back(BACK + "?src=yandex", "#y-%d" % review_id))
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?src=yandex"))

    @app.route("/reviews/yandex/<int:review_id>", methods=["POST"])
    @login_required
    def reviews_yandex_edit(review_id):
        _who()
        try:
            yandex.update(get_conn(), review_id, request.form, local_iso(), author())
            flash("Отзыв изменён.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?src=yandex", "#y-%d" % review_id))

    @app.route("/reviews/yandex/<int:review_id>/delete", methods=["POST"])
    @login_required
    def reviews_yandex_delete(review_id):
        _who()
        try:
            yandex.delete(get_conn(), review_id, local_iso(), author())
            flash("Отзыв удалён.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?src=yandex"))

    @app.route("/reviews/yandex/<int:review_id>/answer", methods=["POST"])
    @login_required
    def reviews_yandex_answer(review_id):
        """«Ответили в Яндексе»: a mark and our text for the count; nothing is sent."""
        _who()
        try:
            on = request.form.get("answered") == "1"
            yandex.set_answer(get_conn(), review_id, on, request.form.get("text"), local_iso(), author())
            flash("Отмечено: ответили в Яндексе." if on else "Отметка ответа снята.", "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?src=yandex", "#y-%d" % review_id))

    @app.route("/reviews/yandex/<int:review_id>/link", methods=["POST"])
    @login_required
    def reviews_yandex_link(review_id):
        _who()
        conn = get_conn()
        raw = str(request.form.get("order_id") or "").strip()
        order_id = _int(raw)
        try:
            if raw and order_id is None:
                raise reviews.ReviewError("Номер заказа — число.")
            if order_id is None:
                reviews.set_links(conn, "yandex", [review_id], "reject", local_iso(), author())
                flash("Привязка к заказу снята.", "ok")
            else:
                reviews.tie(conn, "yandex", review_id, order_id, local_iso(), author())
                flash("Отзыв привязан к заказу №%d." % order_id, "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?src=yandex", "#y-%d" % review_id))

    @app.route("/reviews/ask/call/<int:order_id>", methods=["POST"])
    @login_required
    def reviews_ask_call(order_id):
        """«Задача «Позвонить»» of an order without a chat (2026-12-15): one open task at a time; the row then says «Задача поставлена ДД.ММ»."""
        _who()
        if not can("orders", "edit"):
            abort(403)
        from .. import order_notify
        conn = get_conn()
        try:
            review_ask.call_task(conn, order_id, local_iso(), current_user()["login"], order_notify.get_owner_login(conn), author())
            flash("Задача «Позвонить» по заказу №%d поставлена." % order_id, "ok")
        except reviews.ReviewError as err:
            flash(str(err), "error")
        return redirect(_back(BACK + "?tab=ask", "#ask-%d" % order_id))

    @app.route("/reviews/ask/send", methods=["POST"])
    @login_required
    def reviews_ask_send():
        """«Попросить» / «Попросить выбранных» after the window that showed the text: sent into the chat at once (a person's press; the
        switch «Автозапрос» is of the automatic only), or, outside the window, put off to its start («queue»). At most MAX_MANUAL."""
        _who()
        conn, now = get_conn(), local_iso()
        ids = _ids("o")
        if not ids:
            flash("Отметьте заказы галочками.", "error")
            return redirect(BACK + "?tab=ask")
        if len(ids) > review_ask.MAX_MANUAL:
            flash("За раз — не больше %d заказов: отправлены первые %d." % (review_ask.MAX_MANUAL, review_ask.MAX_MANUAL), "error")
        if not message_texts.enabled(conn, message_texts.REVIEW_ASK):     # ТЗ 108
            flash("Сообщение «%s» выключено в «Настройка → Шаблоны сообщений»: просьба об отзыве не отправляется." % message_texts.entry(
                message_texts.REVIEW_ASK)["name"], "error")
            return redirect(BACK + "?tab=ask")
        made = review_ask.ask(conn, ids, _deliver(conn, now), now, author(), queue=request.form.get("mode") == "queue")
        back = _back(BACK + "?tab=ask")
        parts = [("отправлено", made["sent"]), ("в очереди до начала окна", made["queued"]), ("не отправлено", made["failed"]),
                 ("неизвестно, ушло ли", made["unknown"]), ("пропущено (уже просили или есть отзыв)", made["skipped"])]
        line = ", ".join("%s: %d" % (word, n) for word, n in parts if n)
        flash("Просьба об отзыве — %s." % (line or "нечего отправлять"), "error" if made["failed"] or made["unknown"] else "ok")
        return redirect(back)
