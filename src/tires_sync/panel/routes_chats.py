"""«Чаты»: Avito chats of the accounts that work with messages, with the deal each one belongs to."""
from __future__ import annotations

import re
import secrets
from pathlib import Path

from flask import abort, flash, g, jsonify, redirect, render_template, request, session

from .. import ad_stats, catalog_archive, chat_deals as deals, chat_handover, chats, connections, order_engine as engine, order_manager as mgr, order_offers, order_points as points, order_wait, orders, store, trash
from .. import chat_oth, order_autosend, order_notes, order_search, oth_sale, webmim_orders
from . import service
from ..avito import AvitoClient
from ..transport import urllib_transport
from .common import author, can, chat_of_other_point, get_conn, login_required, own_logins, own_point, point_account, safe_path
import functools
import logging
from datetime import datetime
from urllib.parse import urlencode

from .routes_design import office_page, point_page
from .routes_main import context
from .routes_orders import local_iso, local_now, offer_send, send_offer

LIST_LIMIT = 200
AD_LOOKUP_TIMEOUT = 5         # seconds the press of «Создать заказ» waits for Avito's word on one ad it does not know yet
# the tabs of the list (ТЗ №93, the owner 2026-11-25): «Все» first and by default (every chat, as Avito lists them), «Непрочитанные» is the
# one «Ждут ответа» of the menu (chats.waiting, its number on the tab), «Не требуют ответа» is gone (such a chat is in «Все» and «Открытые»).
# Every chat is in «Все»; «Открытые» + «Закрытые» = «Все»; «С заказом» + «Без заказа» = «Все» (the closed chats too).
FILTERS = {"": "Все", "open": "Открытые", "wait": "Непрочитанные", "deal": "С заказом", "nodeal": "Без заказа", "closed": "Закрытые"}
OLD_FILTERS = {"noreply": ""}             # a tab no more (a bookmark, a saved choice of page_prefs): «Все», never an error


def filter_key(value) -> str:
    """The tab of `?f=`: a known one, an old one renamed (OLD_FILTERS), else «Все»."""
    value = str(value or "")
    return value if value in FILTERS else OLD_FILTERS.get(value, "")


def in_filter(flt: str, chat: dict, waiting: set) -> bool:
    """The chat is in the tab `flt` (FILTERS). A chat whose order is being made (order_id = -1, chat_deals' claim) has no order yet."""
    if flt == "open":
        return chat["status"] != "closed"
    if flt == "closed":
        return chat["status"] == "closed"
    if flt == "wait":
        return chat["id"] in waiting
    if flt == "deal":
        return (chat["order_id"] or 0) > 0
    if flt == "nodeal":
        return not (chat["order_id"] or 0) > 0
    return True


def before_placed(conn, stage: dict) -> bool:
    """The order is not placed yet: «Подобрать позицию» and «Клиент ждёт эту шину» in the order panel of a chat are shown up to the stage
    «Заказ оформлен» only (the owner 2026-11-08). The stages before it (new, wait, from a point) and a user's open stage standing before it."""
    if stage["code"] in ("new", "talk", "wait", orders.FROM_POINT[0]):
        return True
    if stage["code"] in orders.PLACED_CODES or stage["kind"] != "open" or stage["code"] in ("return", orders.RETURN_AGREE, orders.RETURN_GIVEN):
        return False
    placed = orders._placed_stage(conn, stage)
    return placed is not None and stage["position"] < placed["position"]


def _int(value):
    text = str(value or "").strip()
    return int(text) if text.isascii() and text.isdigit() else None


def _to_own_point(conn, card_id) -> None:
    """An order the manager of a point makes from a chat is of the point (else the manager would not see it); another point's is never taken.
    The order of a chat of a point's account has the point already (chat_deals binds it by the account): this is for an account of several points.
    The rules of that binding (the owner 2026-10-22): an open order whose point no person took off."""
    point = own_point()
    if point is not None:                                                 # one UPDATE with the condition: a «Взять» of another point meanwhile wins
        stamp = local_iso()
        if deals.claim_point(conn, card_id, point, stamp, author(), "%s: %s" % (orders.LABELS["point_id"], point), auto=True):
            conn.commit()
            deals.fire_point_rules(conn, card_id, stamp)                 # the rules of the point, which the new order could not see
        else:
            conn.commit()


def _took(conn, chat_row) -> None:
    """The staff answered the client in the chat: a client a point handed over from it (an order, or «Передать клиента») is «взят в работу»
    (never by the point itself).
    A failure here never spoils the answer that went."""
    if own_point() is not None or not can("orders", "edit"):
        return
    try:
        mgr.take_chat(conn, chat_row, "ответил в чате", author(), local_iso())
    except Exception:
        conn.rollback()
        logging.getLogger(__name__).exception("the handed-over client of chat %s could not be marked taken", chat_row)
    try:
        chat_handover.take(conn, chat_row, author(), local_iso())         # «Передать клиента» (2026-11-02): the answer takes it too
    except Exception:
        conn.rollback()
        logging.getLogger(__name__).exception("the chat handover of chat %s could not be marked taken", chat_row)


def _handed_all(conn) -> list:
    """«Переданы с точек» above the office's list of chats (2026-12-05): every chat handed over and not taken, whatever the page, the tab or
    the account of the filter — oldest first."""
    found = chat_handover.open_of(conn)
    if not found:
        return []
    names = {r[0]: r[1] or "" for r in conn.execute("SELECT id, peer_name FROM avito_chat WHERE id IN (%s)" % ",".join("?" * len(found)), list(found))}
    return [{"chat_row": row, "point": h["point"], "at": h["at"], "name": names.get(row, "")} for row, h in found.items()]


def handed_mark(kind: str, key):
    """The template's mark of a handover (chat_handover.marks, the owner 2026-12-05): «Передан точкой «X»» for the office, «Передан вами»
    for the point that handed the client over; the marks read once per request."""
    if "handed_marks" not in g:
        g.handed_marks = chat_handover.marks(get_conn())
    return chat_handover.mark_for(g.handed_marks, kind, key, own_point())


def _chat_or_404(conn, chat_row):
    chat = chats.get_chat(conn, chat_row)
    if chat is None:
        abort(404)
    return chat


SEARCH_MAX = chats.SEARCH_MAX


def _search(conn, q: str) -> set:
    """The chats a search finds (chats.find: the name, the messages, a phone, the number of the order); for the manager of a point an order
    finds its chat only when it is of the own point, as in the one search. Returns the chat rows."""
    return chats.find(conn, q, point=own_point())


ANSWERING_ROLES = chats.ANSWERING_ROLES                                          # who may answer a chat: the roles with «Чаты» to change


def _answerers(conn) -> list:
    """[(login, name)] of the panel users who may be given a chat; the owner's shared login first."""
    from flask import current_app
    from .. import users
    owner = current_app.config["AUTHOR"]
    found = [(owner, users.person_name(conn, owner, owner) if users.person_name(conn, owner, owner) != owner else "Администратор")]
    for u in users.list_users(conn):
        if u["active"] and u["role"] in ANSWERING_ROLES and u["login"] != owner:
            found.append((u["login"], u["display_name"] or u["login"]))
    return found


def _keep_query():
    args = [(k, v) for k, v in request.form.items() if v and ((k == "f" and v in FILTERS) or (k == "acc" and _int(v) is not None) or k == "q")]
    args = [(k, " ".join(v.split())[:SEARCH_MAX] if k == "q" else v) for k, v in args]
    return ("?" + urlencode(args)) if args else ""

log = logging.getLogger(__name__)

_SIZE = re.compile(r"\b(?:(\d{3})\s*/\s*(\d{2})\s*(?:[zZ]?[rRрР]|/)\s*(\d{2}(?:[.,]5)?)|\d{3}\s*[rRрР]\s*\d{2})\s*[cCсС]?(?!\w|[.,]\d)")   # 225/45 R17, 245/40 ZR18, 225/45/17, 195 R14C
_INDEX_AFTER_SIZE = re.compile(r"^[\s.,;]*(?:\d{2,3}(?:/\d{2,3})?\s*[A-Za-zА-Яа-я]{1,2}\b|XL\b|RF\b|Run\s*Flat\b)(?:\s*(?:XL|RF)\b)?", re.I)
_INDEX_AT_END = re.compile(r"\s+\d{2,3}(?:/\d{2,3})?\s?[HTVWYSRQPUZНТВ]{1,2}\s*$")     # the index written after the model, in capitals
_NOISE = re.compile(r"\b(?:шины|шина|резина|покрышки?|колёса|колеса|комплект|зимние|летние|всесезонные|шипованные|липучка|б/у|новые|XL|RF|run[\s-]*flat)\b|(?:\d+\s*)?шт\.?(?!\w)", re.I)


def _title_search(title: str) -> str:
    """The catalog search for an ad that is not ours: its title (model and size) without the index of load and speed that follows the size, the
    common filler words and the «C» of the size (the catalog search wants every word of the query found in one field of the position)."""
    text = title or ""
    m = _SIZE.search(text)
    if m:
        tail = _INDEX_AFTER_SIZE.sub("", _NOISE.sub(" ", text[m.end():]), count=1)
        size = "%s/%sR%s" % m.group(1, 2, 3) if m.group(1) else ""      # width and height are unknown for «195 R14C»: only the words remain
        text = text[:m.start()] + " " + size + " " + _INDEX_AT_END.sub("", tail)
    return " ".join(w for w in _NOISE.sub(" ", text).split() if re.search(r"\w", w))


MIM_CATALOG = webmim_orders.SERVERS["prod"] + "/catalog"


def mim_search_url(goods_id: str, code: str) -> str:
    """«Товар МИМ» in the chat (the owner 2026-12-07): the supplier's own catalog (WebMIM, the cabinet's login) searched by the maker's article,
    so that a manager does not open our ad on Avito from another account. The catalog takes its search from the address (?search=…, the
    tyres' tab filterType=tyre); a page of the position itself needs WebMIM's inner id, which the unload does not give. Empty: no article, or a
    position of another supplier (its id is «s<N>-…»)."""
    if not code or re.match(r"s\d+-", goods_id or ""):
        return ""
    return MIM_CATALOG + "?" + urlencode({"filterType": "tyre", "search": code})


def register(app) -> None:
    app.jinja_env.globals["handed_mark"] = handed_mark
    def _product(live, traced):
        """The position behind the ad of a chat: the link to it in our catalog (not Avito's page: a click there counts as a view and may cost
        advertising money) and what the supplier had at the last unload. None when the ad is not ours."""
        if traced is None:
            return None
        goods_id = traced[0]
        offer = live.get(goods_id)
        article = (offer.code if offer else "") or goods_id                         # the maker's article is what the catalog search finds best
        return {"code": article, "catalog_url": "/catalog?" + urlencode({"q": article}), "stock": offer.stock if offer else None,
                "mim_url": "" if own_point() is not None else mim_search_url(goods_id, offer.code if offer else "")}     # the supplier's cabinet: the office only

    def _live_offers(conn):
        try:
            _conn, _settings, parsed, _ref = context(app)
            return parsed.offers
        except Exception:
            log.exception("the unload is not readable for the waiting list of a chat")
            return {}

    def _catalog_offers(conn):
        """Every tire the catalog knows: today's unload and the positions the supplier took away (the permanent base). Only for the press of the button."""
        live = _live_offers(conn)
        return list(live.values()) + [o for o, _ in catalog_archive.gone_offers(conn) if o.goods_id not in live]

    def _wait_prefill(conn, chat, live, traced):
        """What the form «Клиент ждёт эту шину» starts with: the tire of the ad when the catalog knows it (one lookup, not a scan), else what the title says."""
        offer = (live.get(traced[0]) or catalog_archive.gone_offer(conn, traced[0])) if traced else None
        if offer is not None:
            return {"line": order_wait.line_from_offer(offer), "source": "каталога"}
        line = order_wait.line_from_title(chat["item_title"], {order_wait._offer_brand(o) for o in live.values()})
        return {"line": line, "source": "названия объявления" if len(line) > 1 else ""}

    def _position_provider(conn, chat_row):
        """Prices the position of the ad of a chat as the feed of the chat's account prices it today (order_offers.account_for); no unload or
        no price is a lesser trouble than no deal."""
        try:
            _conn, settings, parsed, ref = context(app)
            account = order_offers.account_for(conn, chat_row=chat_row)
        except Exception:
            log.exception("the position of a chat ad was not priced: the unload is not readable")

            def unreadable(goods_id, pack):
                raise orders.OrderError("выгрузка поставщика не прочитана")
            return unreadable
        day = local_now().date().isoformat()

        def provider(goods_id, pack):
            try:
                # the owner 2026-11-24 (Kumho WS-31): the Id of the ad may be not in today's unload (a position without a number of its own gets
                # an Id from its content, and it moves when the supplier rewrites a name). The supplier's data decide: the code, else the one
                # position the ad's title names exactly, else the permanent base of positions (order_search.locate, the same as the card's row).
                try:
                    return order_offers.item_args(conn, settings, parsed, ref, goods_id, day, account)      # its code in today's unload
                except orders.OrderError:
                    if goods_id in parsed.offers:                       # the position is there: its own trouble (no price)
                        raise
                title = (chats.get_chat(conn, chat_row) or {}).get("item_title") or ""
                found = order_search.locate(conn, parsed, goods_id, [title])
                args = order_search.located_args(conn, settings, parsed, ref, found, day, account, ad_goods_id=goods_id)   # the price of the ad itself
                return dict(args, notes=order_search.notes(found, "chat"))
            except orders.OrderError:
                raise
            except Exception as err:
                log.exception("the position of a chat ad was not priced")
                raise orders.OrderError("цена не посчитана (%s)" % type(err).__name__)
        return provider

    def _ad_lookup(conn):
        """Asks Avito for our Id of the ad of a chat the list of our ads does not know yet (ad_stats.lookup_one): one short request."""
        def lookup(chat):
            box = app.config.get("SECRET_BOX")
            if box is None:
                raise deals.NoLookup()
            client_id = connections.get_secret(conn, box, "avito", chat["account_id"], "client_id")
            client_secret = connections.get_secret(conn, box, "avito", chat["account_id"], "client_secret")
            if not client_id or not client_secret:
                raise deals.NoLookup()
            http = app.config.get("AVITO_HTTP") or functools.partial(urllib_transport, timeout=AD_LOOKUP_TIMEOUT)
            ad_stats.lookup_one(conn, AvitoClient(client_id, client_secret, http=http), chat["account_id"], chat["item_id"],
                                chat["item_title"], local_now())
        return lookup

    @app.route("/orders/<int:card_id>/ad-position", methods=["POST"])
    @login_required
    def order_ad_position(card_id):
        """«Подставить позицию из объявления» (2026-11-03): the order made from a chat got no position because the ad was not known then."""
        conn = get_conn()
        if own_point() is not None:
            abort(403)
        try:
            card = orders.get_card(conn, card_id)
        except orders.OrderError:
            abort(404)
        chat = deals.ad_position_chat(conn, card)
        try:
            flash(deals.add_ad_position(conn, card_id, _position_provider(conn, chat["id"]) if chat else None, _ad_lookup(conn),
                                        local_iso(), author()), "ok")
        except orders.OrderError as err:
            flash(str(err), "error")
        return redirect("/orders/%d" % card_id)

    @app.route("/chats")
    @app.route("/chats/<int:chat_row>")
    @login_required
    def chats_page(chat_row=None):
        conn = get_conn()
        flt = filter_key(request.args.get("f", ""))
        acc = _int(request.args.get("acc"))
        mine = own_point() is not None                                    # the manager of a point: the chats of the point's account only (in the query)
        if mine:
            acc = point_account()
        every = None                                                      # «acc=all»: all the accounts though the person has an account of their own
        if not mine and acc is None:
            default = connections.chats_default_account(conn, author())   # the account the person answers for (the owner 2026-10-29)
            if default is not None:
                every = "all" if request.args.get("acc") == "all" else None
                acc = default if every is None else None
        q = " ".join(request.args.get("q", "").split())[:SEARCH_MAX]
        number = chats.CHAT_NUMBER.fullmatch(q) if q and chat_row is None else None
        if number:                                                        # «Ч-7684» (2026-12-05): straight into the chat, whatever the account
            wanted = chats.get_chat(conn, int(number.group(1)))
            if wanted is not None and (not mine or wanted["account_id"] == acc):
                return redirect("/chats/%d" % wanted["id"])
        answerers = _answerers(conn)
        found = _search(conn, q) if q else None
        accounts = [a for a in connections.list_accounts(conn) if (a["chats_enabled"] or a["id"] == acc) and (not mine or a["id"] == acc)]
        enabled = {a["id"] for a in connections.list_accounts(conn) if a["chats_enabled"]}
        rows, place, opened, scope = [], {}, None, []
        for chat in (chats.list_chats(conn, acc) if not mine or acc is not None else []):
            if chat["account_id"] not in enabled and acc is None:
                continue
            if found is not None and chat["id"] not in found:
                continue
            place[chat["id"]] = len(place)
            scope.append(chat)
            if chat["id"] == chat_row:                                    # the open chat (owner's word 2026-10-24 (6)): see below
                opened = chat
        waiting = chats.waiting(conn, scope, g.setdefault("chat_wait_starts", {}))                              # «Непрочитанные»: one definition with the menu (п. 7, 2026-11-08)
        rows = [c for c in scope if in_filter(flt, c, waiting)]
        total = len(rows)
        fits = chat_row is not None and any(c["id"] == chat_row for c in rows)   # in the state, maybe beyond the first LIST_LIMIT
        rows = rows[:LIST_LIMIT]
        kept = False
        if opened is not None and all(c["id"] != chat_row for c in rows):   # answered, read, closed: it stays in its place, not in «Всего»
            rows = sorted(rows + [opened], key=lambda c: place[c["id"]])
            kept = opened["kept"] = not fits                              # «вне фильтра» on its row only when it is out of the state
        names = {} if mine else {a["id"]: a["name"] for a in connections.list_accounts(conn)}   # a point never sees an account's name (2026-10-29)
        for chat in rows:
            chat["deal"] = None
            chat["last_avito"] = chats.unsupported_link(chat["last_text"], chat["chat_id"])     # Avito's stub instead of the text: a short label
            if chat["order_id"]:
                try:
                    card = orders.get_card(conn, chat["order_id"])
                    if not (mine and card["point_id"] not in (None, own_point())):      # an order of another point is not named
                        chat["deal"] = {"id": card["id"], "name": card["client_name"], "stage": card["stage"]["name"]}
                except orders.OrderError:
                    pass
            chat["account_name"] = names.get(chat["account_id"], "")
            chat["ref"] = deals.ref(chat["id"])
            chat["waiting"] = chat["id"] in waiting                         # a label «ждёт ответа», no time (the owner 2026-11-08, п. 8)
        current, messages, deal = None, [], None
        if chat_row is not None:
            current = _chat_or_404(conn, chat_row)
            current["account_name"] = names.get(current["account_id"], "")
            current["ref"] = deals.ref(current["id"])
            live = _live_offers(conn)
            traced = deals.ad_goods(conn, current["account_id"], current["item_id"])
            current["product"] = _product(live, traced)
            current["catalog_url"] = current["product"]["catalog_url"] if current["product"] else (
                "/catalog?" + urlencode({"q": _title_search(current.get("item_title"))}) if current.get("item_title") else "")
            current["wait"] = _wait_prefill(conn, current, live, traced)
            current["waiting"] = current["id"] in (waiting if current["id"] in place else chats.waiting(conn, [current], g.setdefault("chat_wait_starts", {})))
            messages = chats.thread(conn, current)                        # the order window draws the same (routes_orders.order_chat_view)
            current["oth"] = chat_oth.suggest(conn, live, traced[0] if traced else None, current["item_title"], messages, own_point())
            if current["order_id"]:
                try:
                    deal = orders.get_card(conn, current["order_id"])
                    if mine and deal["point_id"] not in (None, own_point()):
                        raise orders.OrderError("another point")
                    deal["totals"] = orders.totals(deal["items"])
                    deal["days"] = int(orders._seconds_on_stage(deal["entered_at"], local_now()) // 86400)
                    deal["earlier"] = [i for i in deals.earlier_deals(conn, current) if i != deal["id"]]
                    if mine:                                                     # the numbers of other points' orders are not the point's
                        ours = {r[0] for r in conn.execute("SELECT id FROM order_card WHERE point_id = ?", (own_point(),))}
                        deal["earlier"] = [i for i in deal["earlier"] if i in ours]
                    # a client who waits for a tire is not to be placed yet: no «не хватает» there (the owner 2026-11-09)
                    deal["gaps"] = [] if deal["stage"]["code"] == "wait" else orders.gaps_to_place(conn, deal)
                    deal["before_placed"] = before_placed(conn, deal["stage"])
                    if mine:                                                     # never an account's name (the owner 2026-10-29)
                        deal["comment"] = orders.without_account_names(conn, deal["comment"])
                        deal["tags"] = [t for t in deal["tags"] if t.lower() not in orders.account_tags(conn)]
                except orders.OrderError:
                    deal = None
        def link(f, a):
            args = urlencode([kv for kv in (("f", f), ("acc", a), ("q", q)) if kv[1]])
            return "/chats" + ("?" + args if args else "")
        # two buttons (owner's word 2026-10-24): «Состояние» and «Аккаунт»; each keeps the other one and the search
        filter_menus = [("Состояние: " + FILTERS[flt], [(label, link(k, acc or every), k == flt) for k, label in FILTERS.items()])]
        if not mine and (len(accounts) > 1 or acc is not None):                     # an account in the address can always be dropped; a point's is fixed
            filter_menus.append(("Аккаунт: " + ((names.get(acc) or "аккаунт №%d" % acc) if acc is not None else "Все аккаунты"),
                                 [("Все аккаунты", link(flt, every or ("all" if connections.chats_default_account(conn, author()) else None)), acc is None)]
                                 + [(a["name"], link(flt, a["id"]), a["id"] == acc) for a in accounts]))
        handed = chat_handover.open_of(conn, [c["id"] for c in rows] + ([current["id"]] if current else []))   # «передан с точки» (2026-11-02)
        handoff = None
        if current and mine and current["account_id"] == point_account() and not chat_of_other_point(current["id"]):   # what the POST allows
            handoff = {"action": "/chats/%d/handoff" % current["id"], "done": handed.get(current["id"])}
        take = handed.get(current["id"]) if current and not mine and can("orders", "edit") else None
        handed_all = _handed_all(conn) if not mine else []                    # the office: every chat a point handed over
        hreq = chat_handover.of_chat(conn, current["id"]) if current and not mine and can("orders", "edit") else None   # its request (2026-12-05)
        can_send = bool(current) and any(a["id"] == current["account_id"] and a["chats_send"] and a["chats_enabled"] for a in connections.list_accounts(conn))
        offer = send_offer(conn, deal["id"], chat_row) if deal else None
        stages = orders.list_stages(conn, (deal.get("stage") or {}).get("pipeline_id") or orders.DEFAULT_PIPELINE) if deal else orders.list_stages(conn)
        if deal and own_point() is not None and deal["id"] in points.own_sales(conn, own_point()):     # its own sale: the four (and where it is)
            stages = [s for s in stages if s["code"] in points.POINT_STAGES or s["id"] == deal["stage_id"]]
        return render_template(office_page(point_page("chats.html")), deal_note=order_notes.person_text(deal["comment"]) if deal else "", offer=offer, handoff=handoff, handed=handed, handed_all=handed_all, hreq=hreq, take=take, can_send=can_send, live_sig=chats.signature(conn, chat_row), reply_token=secrets.token_hex(12), image_token=secrets.token_hex(12), sends=order_autosend.office_sends(chats.pending_sends(conn, [current["id"]], local_iso()), own_point() is not None) if current else [], draft=session.get("draft_%d" % chat_row, "") if chat_row else "", rows=rows, total=total, wait_n=len(waiting), kept=kept, current=current, messages=messages, deal=deal, flt=flt, filters=FILTERS, acc=acc, filter_menus=filter_menus,
                               accounts=accounts, stages=stages, statuses=chats.STATUSES, q=q, answerers=answerers, answer_names=dict(answerers),
                               unsearch="/chats" + ("?" + urlencode([kv for kv in (("f", flt), ("acc", acc or every)) if kv[1]]) if (flt or acc or every) else ""), every=every,
                               query=("?" + urlencode([kv for kv in (("f", flt), ("acc", acc or every), ("q", q)) if kv[1]])) if (flt or acc or every or q) else "")

    def back(chat_row):
        return redirect("/chats/%d%s" % (chat_row, _keep_query()))

    def sent_back(chat):
        """Where «Отправить» comes back: the order window it was pressed in (`to=order`, the column «Чат Авито», the owner 2026-11-09) — only
        the window of the chat's own order, never an address from the form; else the chat, as before."""
        if request.form.get("to") == "order" and chat.get("order_id"):
            return redirect("/orders/%d#order-chat" % chat["order_id"])
        return back(chat["id"])

    @app.route("/chats/<int:chat_row>/status", methods=["POST"])
    @login_required
    def chat_status(chat_row):
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        try:
            chats.set_status(conn, chat_row, request.form.get("status", ""), local_iso())
        except ValueError as err:
            flash(str(err))
        if request.form.get("back") == "alerts":                       # «Не требует ответа» / «Закрыть» on «Срочно ответить»
            return redirect("/alerts")
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/assign", methods=["POST"])
    @login_required
    def chat_assign(chat_row):
        """Who answers the chat: one of the panel users who may answer chats, or nobody."""
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        login = request.form.get("responsible", "").strip()
        names = dict(_answerers(conn))
        if login and login not in names:
            flash("Такого пользователя нет среди тех, кто отвечает в чатах.")
            return back(chat_row)
        chats.set_responsible(conn, chat_row, login, local_iso(), author())
        flash("Ответственный за чат: %s." % names[login] if login else "Ответственный за чат снят.", "ok")
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/items/add", methods=["POST"])
    @login_required
    def chat_items_add(chat_row):
        """«Добавить в заказ» from the chat: the position picked in the list (the same search as the order window) goes to the chat's order
        with the money of today, as the order window adds it (order_offers.item_args, orders.add_item); back to the chat."""
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        if not chat["order_id"] or chat["order_id"] <= 0:
            flash("У чата нет заказа: сначала создайте или привяжите заказ.")
            return back(chat_row)
        if _int(request.form.get("order_id")) not in (None, chat["order_id"]):
            flash("Чат уже привязан к другому заказу (№%d): проверьте и добавьте позицию ещё раз." % chat["order_id"])
            return back(chat_row)
        goods_id = request.form.get("goods_id", "").strip()
        if not goods_id:
            flash("Выберите позицию в списке подсказок: начните вводить модель, бренд или размер.")
            return back(chat_row)
        try:
            _conn, settings, parsed, ref = context(app)
            account, day = order_offers.account_for(conn, chat_row=chat_row), local_now().date().isoformat()
            typed = request.form.get("sale_unit", "")
            found = None
            if own_point() is None:                     # ТЗ 94: the office adds any position of the base (no stock, out of the feed, gone)
                try:
                    found = order_search.locate(conn, parsed, goods_id)
                except order_search.NotLocated as err:
                    raise orders.OrderError(order_search.first_line(err))
                args = order_search.located_args(conn, settings, parsed, ref, found, day, account, manual_sale=typed)
            else:
                args = order_offers.item_args(conn, settings, parsed, ref, goods_id, day, account)
            if typed.strip():
                args["sale_unit"] = typed
            stamp = local_iso()
            orders.add_item(conn, chat["order_id"], qty=request.form.get("qty", "1"), now=stamp, author=author(), commit=found is None, **args)
            if found is not None:
                order_search.write_notes(conn, chat["order_id"], order_search.notes(found, "item"), stamp, author())
                conn.commit()
            flash("В заказ №%d добавлено: %s." % (chat["order_id"], args.get("name") or goods_id), "ok")
            from .routes_orders import prepay_follow                 # a whole prepayment follows the sum (2026-12-14)
            prepay_follow(conn, chat["order_id"])
            if found is not None and found.how == "base":           # the office's page: the stock of the supplier is to check
                flash("Позиции «%s» нет в выгрузке поставщика сегодня: проверьте наличие у поставщика перед заказом." % args["name"][:120], "error")
            if found is not None and found.warning():
                flash(found.warning(), "error")
        except orders.OrderError as err:
            flash(str(err))
        return back(chat_row)

    REFRESH_EVERY = 15                                                                # seconds between two reads of Avito that open pages may start

    @app.route("/chats/refresh", methods=["POST"])
    @login_required
    def chats_refresh():
        """An open «Чаты» page asks for fresh messages every few seconds: read the newest chats of Avito (at most once in REFRESH_EVERY seconds for all
        pages) and answer with the signature of what the page shows; the page reloads itself when it differs from the one it was drawn with."""
        conn = get_conn()
        box = app.config.get("SECRET_BOX")
        chat_row = _int(request.form.get("chat"))
        if own_point() is not None and chat_row is not None and (chats.get_chat(conn, chat_row) or {}).get("account_id") != point_account():
            chat_row = None                                               # the manager of a point: the signature of the own chats only
        stamp = local_now()
        last = store.get_state(conn, "chats_refresh_at")
        due = box is not None and (not last or (stamp - datetime.fromisoformat(last)).total_seconds() >= REFRESH_EVERY)
        if due:
            store.set_state(conn, "chats_refresh_at", stamp.isoformat(timespec="seconds"))
            lock_path = Path(app.config["DB_PATH"]).resolve().parent / ".chats.lock"
            with chats.sync_lock(lock_path) as held:
                if held:
                    for account in connections.list_chat_accounts(conn):
                        try:
                            client_id = connections.get_secret(conn, box, "avito", account["id"], "client_id")
                            client_secret = connections.get_secret(conn, box, "avito", account["id"], "client_secret")
                            if client_id and client_secret:
                                client = AvitoClient(client_id, client_secret, http=app.config.get("AVITO_HTTP") or urllib_transport)
                                chats.sync_account(conn, client, account["id"], local_iso(), max_pages=1)
                        except Exception:                                          # a miss of Avito must not break the page: the timer reads again in a minute
                            conn.rollback()
        return jsonify(sig=chats.signature(conn, chat_row))

    def _writer(conn, chat):
        """An Avito client of the account of the chat that may write: the replies and the photos to the client."""
        box = app.config.get("SECRET_BOX")
        if box is None:
            raise chats.ChatError("Мастер-ключ недоступен: ключи Авито не расшифровать.")
        client_id = connections.get_secret(conn, box, "avito", chat["account_id"], "client_id")
        client_secret = connections.get_secret(conn, box, "avito", chat["account_id"], "client_secret")
        if not client_id or not client_secret:
            raise chats.ChatError("У аккаунта не заданы ключи Авито.")
        return AvitoClient(client_id, client_secret, http=app.config.get("AVITO_HTTP") or urllib_transport, allow_write=True)

    def send_again(conn, chat, token):
        """«Отправить снова» of a send the sync found not delivered (chats.pending_sends): its kept text once more under its own mark, by this
        press only; the reply form's right. Back to the chat, or to `back` (the order's card)."""
        row = conn.execute("SELECT status, text, photo FROM chat_send_log WHERE token = ? AND chat_row = ?", (token[:64], chat["id"])).fetchone()
        if row is not None and row[0] == "sent":
            flash("Это сообщение уже отправлено клиенту.")
        elif row is None or row[0] != "lost" or row[2] or not row[1]:
            flash("Это сообщение не ждёт повтора: обновите страницу.")
        else:
            try:
                found = chats.send_reply(conn, _writer(conn, chat), chat["id"], row[1], token[:64], local_iso(), author(), again=True)
                flash("Сообщение уже есть в чате Авито: повторно не отправлено." if found == "found" else "Сообщение отправлено клиенту снова.")
            except chats.ChatError as err:                                 # ChatSendUnknown too: the sync checks it again
                flash(str(err))
        target = safe_path(str(request.form.get("back") or ""))
        return redirect(target) if target else back(chat["id"])

    @app.route("/chats/<int:chat_row>/send", methods=["POST"])
    @login_required
    def chat_send(chat_row):
        """The one «Отправить» of a chat: the text, the photo or both. The photo goes first; a text never follows a photo that did not surely go."""
        if own_point() is not None and any(chats.is_system_mark(request.form.get(k)) for k in ("again", "reply_token", "image_token")):
            abort(403)                                                    # a system message's mark is never the point's (token-guard)
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        if request.form.get("again"):
            return send_again(conn, chat, str(request.form.get("again")))
        text = str(request.form.get("text") or "")
        upload = request.files.get("photo")
        data = upload.read(chats.MAX_IMAGE_BYTES + 1) if upload else b""
        plain = chats.CONTROL.sub("", text.replace("\r", "")).strip()           # what send_reply would send: a blank text is no message

        def keep_text():
            session["draft_%d" % chat_row] = text[:2000]                       # the typed text is not lost when it was not sent
        if upload and upload.filename and not data:                           # a chosen photo that came empty: the text must not go without it
            flash("Файл фото пустой: ничего не отправлено. Выберите фото ещё раз.")
            if plain:
                keep_text()
            return sent_back(chat)
        if not data and not plain:
            flash("Ничего не отправлено: напишите ответ или выберите фото.")
            return sent_back(chat)
        if len(plain) > chats.MAX_REPLY:
            flash("Ничего не отправлено: текст ответа длиннее %d знаков." % chats.MAX_REPLY)
            keep_text()
            return sent_back(chat)
        if order_wait.PRICE_GAP in plain:                                    # the form «поставьте цену» of the wait list (the owner 2026-11-27)
            flash("Ничего не отправлено: впишите цену вместо «%s»." % order_wait.PRICE_GAP)
            keep_text()
            return sent_back(chat)
        try:
            writer = _writer(conn, chat)
            if data:
                chats.send_image(conn, writer, chat_row, data, request.form.get("image_token"), local_iso(), author())
        except chats.ChatError as err:                                     # ChatSendUnknown too: its text says not to send the photo again
            if plain:
                lead = "" if isinstance(err, chats.ChatSendUnknown) else "Фото не отправлено: "    # an unsure photo may have gone: never «не отправлено»
                flash("%s%s Текст не отправлен, он остался в поле.%s" % (lead, err, (                 # L2: the text would stop the photo's retry
                    " Если отправить текст сейчас, повтор фото отменится — тогда фото отправьте заново." if isinstance(err, chats.ChatSendRetry)
                    else "")) if data else str(err))
                keep_text()
            else:
                flash(str(err))
            return sent_back(chat)
        if not plain:
            flash("Фото отправлено клиенту.")
            session.pop("draft_%d" % chat_row, None)                       # the field was sent empty: an old draft must not come back
            _took(conn, chat_row)
            return sent_back(chat)
        try:
            chats.send_reply(conn, writer, chat_row, text, request.form.get("reply_token"), local_iso(), author())
            flash("Фото и ответ отправлены клиенту." if data else "Ответ отправлен клиенту.")
            session.pop("draft_%d" % chat_row, None)
            _took(conn, chat_row)
        except chats.ChatSendUnknown as err:
            flash(("Фото отправлено клиенту. %s" % err) if data else str(err))
            session.pop("draft_%d" % chat_row, None)                       # it may have gone: the text must not come back for a second press
        except chats.ChatError as err:
            flash(("Фото отправлено клиенту, а текст не ушёл: %s Текст остался в поле." % err) if data else str(err))
            keep_text()
        return sent_back(chat)

    @app.route("/orders/<int:card_id>/task/<int:task_id>/send", methods=["POST"])
    @login_required
    def order_task_send(card_id, task_id):
        """«Отправить» of the «Отправить клиенту?» window: the message task goes to the client's Avito chat of the order, once per task."""
        conn = get_conn()
        try:
            task = engine.get_task(conn, task_id)
        except orders.OrderError:
            abort(404)
        if task["order_id"] != card_id:
            abort(404)
        text = chats.CONTROL.sub("", str(request.form.get("text") or "").replace("\r", "")).strip()
        ok, sent_to = False, None

        def deliver(chat_row, body, token):
            chats.send_reply(conn, _writer(conn, chats.get_chat(conn, chat_row)), chat_row, body, token, local_iso(), author())
        try:
            if not text or len(text) > chats.MAX_REPLY:
                raise chats.ChatError("Ничего не отправлено: текст сообщения от 1 до %d знаков." % chats.MAX_REPLY)
            sent_to = engine.send_task(conn, task_id, text, deliver, local_iso(), author(), _int(request.form.get("chat")))
            message, ok = "Сообщение отправлено клиенту в чат %s." % deals.ref(sent_to), True
        except (orders.OrderError, chats.ChatError) as err:
            message = str(err)
        except Exception:
            conn.rollback()
            log.exception("the message task %s could not be sent", task_id)
            message = "Сбой панели при отправке. Проверьте чат клиента, прежде чем отправлять ещё раз."
        if ok:
            flash(message)
        back = safe_path(str(request.form.get("back") or ""))
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=ok, message=message)
        if not ok:
            flash(message, "error")
        return redirect(back or "/orders/%d" % card_id)

    @app.route("/chats/<int:chat_row>/send-image", methods=["POST"])
    @login_required
    def chat_send_image(chat_row):
        if own_point() is not None and chats.is_system_mark(request.form.get("image_token")):
            abort(403)                                                    # a system message's mark is never the point's (token-guard)
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        upload = request.files.get("photo")
        data = upload.read(chats.MAX_IMAGE_BYTES + 1) if upload else b""
        try:
            if not data:
                raise chats.ChatError("Выберите фото.")
            chats.send_image(conn, _writer(conn, chat), chat_row, data, request.form.get("image_token"), local_iso(), author())
            flash("Фото отправлено клиенту.")
        except chats.ChatError as err:                                     # ChatSendUnknown too: its text says not to send it again
            flash(str(err))
        return sent_back(chat)

    @app.route("/chats/<int:chat_row>/delete", methods=["POST"])
    @login_required
    def chat_delete(chat_row):
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        try:
            trash.delete_chat(conn, chat_row, local_iso(), author())
        except orders.OrderError as err:
            flash(str(err))
            return back(chat_row)
        flash("Чат %s удалён. Из Авито он больше не загрузится; вернуть его можно в «Удалённых»." % deals.ref(chat["id"]))
        return redirect("/chats%s" % _keep_query())

    @app.route("/chats/<int:chat_row>/link", methods=["POST"])
    @login_required
    def chat_link(chat_row):
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        order_id = _int(request.form.get("order_id"))
        try:
            if order_id is None:
                raise orders.OrderError("Укажите номер заказа.")
            if own_point() is not None and orders.get_card(conn, order_id)["point_id"] != own_point():
                raise orders.OrderError("Заказ №%d не вашей точки: привязать к нему чат нельзя." % order_id)
            row = orders._row(conn, order_id)
            copied = order_id in oth_sale.borrowed_ids(conn, order_id)      # the number of tyres from OTH: the order is still the manager's, no order of WebMIM
            if own_point() is not None and (copied or not (row["webmim_number"] or row["webmim_id"])) and order_id not in points.own_sales(conn, own_point()):
                # the chat of the point's account would make our order the point's own sale, its to edit (the review 2026-10-30): the manager links it
                raise orders.OrderError("Заказ №%d ведёт менеджер: привязать к нему чат может только он." % order_id)
            deals.link_chat(conn, chat_row, order_id, local_iso(), author())
            flash("Чат привязан к заказу №%d." % order_id, "ok")

            def deliver(row, body, token):
                chats.send_reply(conn, _writer(conn, chats.get_chat(conn, row)), row, body, token, local_iso(), author())
            line = mgr.arrived_after_link(conn, order_id, deliver, local_iso(), author())   # «можно забирать» that waited for a chat: once
            if line:
                flash(line, "ok" if line.startswith("Клиенту отправлено") else "error")
        except orders.OrderError as err:
            flash(str(err))
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/unlink", methods=["POST"])
    @login_required
    def chat_unlink(chat_row):
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        try:
            if own_point() is not None:                 # as chat_link: the point never takes the chat off an order the manager keeps (audit 2026-12-23)
                linked = conn.execute("SELECT order_id FROM avito_chat WHERE id = ?", (chat_row,)).fetchone()
                order_id = linked[0] if linked and linked[0] and linked[0] > 0 else None
                card = conn.execute("SELECT point_id FROM order_card WHERE id = ?", (order_id,)).fetchone() if order_id is not None else None
                if card is not None and card[0] is not None and card[0] != own_point():
                    raise orders.OrderError("Заказ №%d не вашей точки: отвязать от него чат нельзя." % order_id)
                if card is not None and card[0] is None:
                    raise orders.OrderError("Заказ №%d ведёт менеджер: отвязать от него чат может только он." % order_id)
            deals.unlink_chat(conn, chat_row, local_iso(), author())
            flash("Чат отвязан. Автоматически он больше не привязывается.")
        except orders.OrderError as err:
            flash(str(err))
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/create-deal", methods=["POST"])
    @login_required
    def chat_create_deal(chat_row):
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        try:
            card_id = deals.create_deal(conn, chat_row, local_iso(), author(), position_provider=_position_provider(conn, chat_row), own_point=own_point(),
                                       ad_lookup=_ad_lookup(conn))
            _to_own_point(conn, card_id)
        except orders.OrderError as err:
            flash(str(err))
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/handoff", methods=["POST"])
    @login_required
    def chat_handoff(chat_row):
        """«Передать клиента» (the owner 2026-11-02): the manager of a point hands the client of a chat of the point's account to the owner and
        the partner (chat_handover.hand): no order; the chat is lit in their «Чаты», each gets a task «Взять клиента» and a Telegram message."""
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        point = own_point()
        if point is None or chat["account_id"] != point_account() or chat_of_other_point(chat_row):
            abort(403)
        now = local_iso()
        try:
            made = chat_handover.hand(conn, point, chat_row, author(), now)
        except chat_handover.HandoverError as err:
            flash(str(err))
            return back(chat_row)
        from .. import point_log, telegram_news
        point_log.record(conn, now, author(), point, "handoff", None, "клиент из чата %s передан офису" % deals.ref(chat_row))     # «История точки»
        # the bell: order_alerts.handover_rows, while it is not taken; Telegram of the office: telegram_news (the owner 2026-12-07), once
        telegram_news.tell_new(conn, app.config.get("SECRET_BOX"), now, tg_http=app.config.get("TG_HTTP") or urllib_transport, kinds=["handover"],
                               base=request.host_url.rstrip("/"))
        flash("Клиент передан в офис: в «Чатах» он подсвечен, у администраторов и операторов задача «Взять клиента».", "ok")
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/take", methods=["POST"])
    @login_required
    def chat_take(chat_row):
        """«Взять клиента» (the office): the light «передан с точки» goes out, the tasks of the handover are done."""
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        if own_point() is not None or not can("orders", "edit"):
            abort(403)
        if chat_handover.take(conn, chat_row, author(), local_iso()):
            flash("Клиент взят в работу.", "ok")
        else:                                                              # two at once: one wins, the other is told who (2026-12-05)
            who = chat_handover.taken_by(conn, chat_row)
            from .. import users
            flash("Клиента из этого чата уже взял %s." % users.person_name(conn, who, app.config["AUTHOR"]) if who else "Клиента из этого чата уже взяли.")
        return back(chat_row)

    @app.route("/chats/<int:chat_row>/wait", methods=["POST"])
    @login_required
    def chat_wait(chat_row):
        conn = get_conn()
        _chat_or_404(conn, chat_row)
        fields = {k: request.form.get(k, "") for k in ("brand", "model", "width", "profile", "radius", "season", "studded", "qty", "any_brand", "any_size")}
        try:
            card_id, added, _moved = deals.wait_from_chat(conn, chat_row, fields, _catalog_offers(conn), local_iso(), author(), own_point=own_point())
            _to_own_point(conn, card_id)
        except orders.OrderError as err:
            flash(str(err))
            return back(chat_row)
        flash("Шина добавлена в лист ожидания, заказ №%d." % card_id if added else "Такая строка уже есть в заказе №%d, второй не добавлено." % card_id)
        return redirect("/orders/%d" % card_id)            # the window of the order, as from the list (the owner 2026-11-09)

    @app.route("/chats/<int:chat_row>/stage", methods=["POST"])
    @login_required
    def chat_stage(chat_row):
        conn = get_conn()
        chat = _chat_or_404(conn, chat_row)
        stage_id = _int(request.form.get("stage_id"))
        try:
            if not chat["order_id"] or stage_id is None:
                raise orders.OrderError("У чата нет заказа или этап выбран неверно.")
            if own_point() is not None and orders.get_card(conn, chat["order_id"])["point_id"] != own_point():
                raise orders.OrderError("Этап заказа №%d меняет администратор: заказ не вашей точки." % chat["order_id"])
            points.check_point_move(conn, own_point(), chat["order_id"], orders.get_stage(conn, stage_id))     # its own sale: the four only
            from .routes_orders import ask_back, ask_oth, back_offer, oth_offer
            asked = oth_offer(conn, orders.get_card(conn, chat["order_id"]), stage_id)
            if asked is not None:                                          # «Шины остаются на точке — на ОТХ?»: the order's card asks (2026-10-29)
                return ask_oth(chat["order_id"], asked)
            back_to = back_offer(conn, orders.get_card(conn, chat["order_id"]), stage_id)
            if back_to is not None:                                        # from «На ОТХ» to the point: a new client or the same (2026-10-30)
                return ask_back(chat["order_id"], back_to)
            stamp = local_iso()
            before = orders.get_card(conn, chat["order_id"])
            moved = orders.move_card(conn, chat["order_id"], stage_id, stamp, author())
            if moved:
                from .. import order_oth                                   # «На возврат» by hand: the task (2026-11-04)
                order_oth.moved_by_hand(conn, before, stamp, author())
                from .. import order_manager                               # «Товар на точке» from the chat: «можно забирать» (2026-10-30)
                send = lambda row, text, token: chats.send_reply(conn, _writer(conn, chats.get_chat(conn, row)), row, text, token, stamp, author())
                arrived = order_manager.arrived_by_move(conn, before, send, stamp, author())
                from .. import order_intercity, order_notify                # «Отправлен» from the chat: as the point's press (2026-11-02)
                from .common import own_logins
                skip = own_logins(conn)                                    # not to the person working as the point (2026-11-02)
                arrived = arrived or order_intercity.shipped_by_hand(conn, before, author(), stamp, send, lambda logins, text: order_notify.tell_people(
                    conn, app.config.get("SECRET_BOX"), logins, text, tg_http=app.config.get("TG_HTTP") or order_notify.urllib_transport, now=stamp,
                    skip_logins=skip))
                if arrived:
                    flash(arrived)
                offer_send(conn, chat["order_id"], stamp)
                if own_point() is not None:                                # «История точки»
                    from .. import point_log
                    point_log.record(conn, stamp, author(), own_point(), "move", chat["order_id"], "этап «%s» (из чата)" % orders.get_stage(conn, stage_id)["name"])
            flash("Заказ №%d перенесён в «%s»." % (chat["order_id"], orders.get_stage(conn, stage_id)["name"]) if moved
                  else "Заказ №%d уже на этом этапе." % chat["order_id"])
        except orders.OrderError as err:
            hint = " Заполните в заказе №%d (кнопка «Открыть» справа) и переведите снова." % chat["order_id"] if chat["order_id"] and "заполните" in str(err) else ""
            flash(str(err) + hint, "error")
        return back(chat_row)

    @app.route("/chats/merge", methods=["POST"])
    @login_required
    def chats_merge():
        conn = get_conn()
        source, target = _int(request.form.get("from_order")), _int(request.form.get("into_order"))
        try:
            if source is None or target is None:
                raise orders.OrderError("Укажите оба заказа.")
            moved = deals.merge_chats(conn, source, target, local_iso(), author())
            flash("Перенесено чатов: %d. Заказ №%d закройте сами." % (moved, source), "ok")
        except orders.OrderError as err:
            flash(str(err))
        return redirect("/orders/%d" % (target or source or 0)) if (target or source) else redirect("/orders")
