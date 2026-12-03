"""«Отзывы» (the owner 2026-12-01): the ratings and the published reviews of the Avito accounts, our answers to them, the link of a review
to an order and the texts of the answers.

Every account on its own, three switches, all off by default (review_account): «Загружать отзывы» (load_on: the hourly load and «Обновить»
read the account; off, it is not read), «Отвечать на отзывы» (answer_on: off, the panel neither answers nor deletes an answer: refused
here, not only hidden), «Просить отзыв» (ask_on: review_ask). Avito gives a review the ad (item) and the name of its author, never a phone
nor a chat: a review is tied to an order only by a person (link_kind «manual») or, as a guess shown «возможно», when exactly one order has a
chat of the same account, the same ad and the same name of the client («possible»). A guess never overrides a person's link."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from . import store
from .avito import AvitoError

ASK_NEEDS_LOAD = ("«Просить отзыв» работает только вместе с «Загружать отзывы»: без загруженных отзывов не видно, оставил ли клиент "
                  "отзыв, поэтому просьбы по этому аккаунту не отправляются и задачи не ставятся. Включите «Загружать отзывы».")
FLAGS = {"load_on": "Загружать отзывы", "answer_on": "Отвечать на отзывы", "ask_on": "Просить отзыв после «Выполнено»"}
SYNC_MINUTES = 60                                     # the scheduled load of an account: once an hour (the failed one too)
MAX_PAGES = 20                                        # 20 × 50 = the newest 1000 reviews per load
MAX_ANSWER = 1000                                     # the length of our answer
MAX_TEMPLATE = 1000
MSK = timezone(timedelta(hours=3))
EDITORS = ("owner", "partner")
AUDIT_ACCOUNT = "review_account"
AUDIT_ANSWER = "review_answer"
AUDIT_ANSWER_DELETE = "review_answer_delete"
AUDIT_LINK = "review_link"
AUDIT_TEMPLATE = "review_template"
log = logging.getLogger("tires_sync.avito_reviews")


class ReviewError(Exception):
    pass


# ---- the switches of an account -----------------------------------------------------------------------------------------------------

def account_flags(conn, account_id: int) -> dict:
    row = conn.execute("SELECT load_on, answer_on, ask_on, ask_since FROM review_account WHERE account_id = ?", (int(account_id),)).fetchone()
    if row is None:
        return {"load_on": False, "answer_on": False, "ask_on": False, "ask_since": ""}
    return {"load_on": bool(row[0]), "answer_on": bool(row[1]), "ask_on": bool(row[2]), "ask_since": row[3] or ""}


def set_account_flags(conn, account_id: int, load_on: bool, answer_on: bool, ask_on: bool, now: str, author: str) -> bool:
    """The three switches of one account; audited. The moment «Просить отзыв» is turned on is kept: older orders are never asked. True if changed."""
    was = account_flags(conn, account_id)
    new = {"load_on": bool(load_on), "answer_on": bool(answer_on), "ask_on": bool(ask_on)}
    if all(was[k] == v for k, v in new.items()):
        return False
    since = (now if new["ask_on"] and not was["ask_on"] else was["ask_since"]) if new["ask_on"] else ""
    conn.execute("INSERT OR REPLACE INTO review_account (account_id, load_on, answer_on, ask_on, ask_since, updated_at, updated_by) "
                 "VALUES (?,?,?,?,?,?,?)", (int(account_id), int(new["load_on"]), int(new["answer_on"]), int(new["ask_on"]), since, now, author))
    store.write_audit(conn, now, author, AUDIT_ACCOUNT, dict(new, account_id=int(account_id)))
    conn.commit()
    return True


def load_accounts(conn) -> List[int]:
    return [r[0] for r in conn.execute("SELECT account_id FROM review_account WHERE load_on = 1 ORDER BY account_id")]


def ask_accounts(conn) -> Dict[int, str]:
    """{account: the moment «Просить отзыв» was turned on} of the accounts that ask. Only with «Загружать отзывы» on as well: without the
    reviews loaded nobody knows whether the client left one already (the review 2026-12-02)."""
    return {r[0]: r[1] or "" for r in conn.execute("SELECT account_id, ask_since FROM review_account WHERE ask_on = 1 AND load_on = 1")}


# ---- the load ---------------------------------------------------------------------------------------------------------------------

def _moment(value) -> str:
    """Avito's moment (unix seconds, or an ISO text) as Moscow time «YYYY-MM-DDTHH:MM:SS»; '' when there is none."""
    if isinstance(value, bool) or value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), MSK).replace(tzinfo=None).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return ""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is not None:
        moment = moment.astimezone(MSK).replace(tzinfo=None)
    return moment.isoformat(timespec="seconds")


def _int(value) -> Optional[int]:
    try:
        return int(value) if value not in (None, "") and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def parse_review(raw: dict) -> Optional[dict]:
    """One review of /ratings/v1/reviews as stored; None without an id. Read defensively: a field missing is empty."""
    if not isinstance(raw, dict) or _int(raw.get("id")) is None:
        return None
    item = raw.get("item") if isinstance(raw.get("item"), dict) else {}
    sender = raw.get("sender") if isinstance(raw.get("sender"), dict) else {}
    answer = raw.get("answer") if isinstance(raw.get("answer"), dict) else {}
    return {"review_id": _int(raw["id"]), "score": _int(raw.get("score")) or 0, "text": str(raw.get("text") or "")[:4000],
            "created_at": _moment(raw.get("createdAt")), "sender_name": str(sender.get("name") or "")[:200],
            "item_id": str(_int(item.get("id")) or ""), "item_title": str(item.get("title") or "")[:300], "stage": str(raw.get("stage") or "")[:40],
            "can_answer": bool(raw.get("canAnswer")), "answer_id": _int(answer.get("id")), "answer_text": str(answer.get("text") or "")[:4000],
            "answer_status": str(answer.get("status") or "")[:40], "answer_at": _moment(answer.get("createdAt")),
            "answer_can_remove": bool(answer.get("canRemove", bool(answer)))}


def _save(conn, account_id: int, review: dict, now: str) -> None:
    conn.execute(
        "INSERT INTO avito_review (account_id, review_id, score, text, created_at, sender_name, item_id, item_title, stage, can_answer, answer_id, "
        "answer_text, answer_status, answer_at, answer_can_remove, fetched_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (account_id, review_id) DO UPDATE SET score = excluded.score, text = excluded.text, created_at = excluded.created_at, "
        "sender_name = excluded.sender_name, item_id = excluded.item_id, item_title = excluded.item_title, stage = excluded.stage, "
        "can_answer = excluded.can_answer, answer_id = excluded.answer_id, answer_text = excluded.answer_text, answer_status = excluded.answer_status, "
        "answer_at = excluded.answer_at, answer_can_remove = excluded.answer_can_remove, fetched_at = excluded.fetched_at",
        (account_id, review["review_id"], review["score"], review["text"], review["created_at"], review["sender_name"], review["item_id"],
         review["item_title"], review["stage"], int(review["can_answer"]), review["answer_id"], review["answer_text"], review["answer_status"],
         review["answer_at"], int(review["answer_can_remove"]), now))


def _norm(name) -> str:
    return " ".join(str(name or "").casefold().replace("ё", "е").split())


def guess_orders(conn, account_id: int, item_id: str, sender_name: str) -> List[int]:
    """The orders whose chat is of this account, this ad and a client of this name (Avito's name of the chat)."""
    name = _norm(sender_name)
    if not item_id or not name:
        return []
    found = set()
    for order_id, peer in conn.execute("SELECT order_id, peer_name FROM avito_chat WHERE account_id = ? AND item_id = ? AND order_id IS NOT NULL",
                                       (account_id, str(item_id))):
        if _norm(peer) == name:
            found.add(order_id)
    return sorted(found)


def relink(conn, account_id: int) -> int:
    """The guesses of an account anew: exactly one order → «possible», else none. A person's link stays; an order a person said «Не тот»
    of is never guessed for that review again (its review stays «rejected»). Returns the guesses made."""
    made = 0
    for row_id, item_id, sender in conn.execute("SELECT id, item_id, sender_name FROM avito_review WHERE account_id = ? AND link_kind != 'manual'",
                                                (account_id,)).fetchall():
        no = rejected(conn, "avito", row_id)
        found = [o for o in guess_orders(conn, account_id, item_id, sender) if o not in no]
        if len(found) == 1:
            conn.execute("UPDATE avito_review SET order_id = ?, link_kind = 'possible' WHERE id = ?", (found[0], row_id))
            made += 1
        else:
            conn.execute("UPDATE avito_review SET order_id = NULL, link_kind = ? WHERE id = ?", ("rejected" if no else "", row_id))
    return made


def sync_account(conn, client, account_id: int, now: str) -> dict:
    """Read the account's rating and reviews (the newest MAX_PAGES pages). An error of Avito (no access to ratings, a network miss) is kept
    in review_rating.error and returned, never raised: the old numbers stay. Returns {"reviews", "error"}."""
    account_id = int(account_id)
    conn.execute("INSERT OR IGNORE INTO review_rating (account_id) VALUES (?)", (account_id,))
    conn.execute("UPDATE review_rating SET tried_at = ? WHERE account_id = ?", (now, account_id))
    conn.commit()
    try:
        info = client.rating_info()
        pages, offset, total = [], 0, None
        for _ in range(MAX_PAGES):
            page = client.reviews(offset=offset, limit=client.REVIEWS_PAGE)
            got = page.get("reviews") if isinstance(page.get("reviews"), list) else []
            total = _int(page.get("total")) if total is None else total
            pages.extend(got)
            offset += len(got)
            if len(got) < client.REVIEWS_PAGE or (total is not None and offset >= total):
                break
    except (AvitoError, OSError, ValueError) as err:
        why = str(err)[:200] or err.__class__.__name__
        if isinstance(err, AvitoError) and err.status in (401, 403):
            why = "нет доступа к отзывам у ключей аккаунта (%s)" % err.status
        conn.execute("UPDATE review_rating SET error = ? WHERE account_id = ?", (why, account_id))
        conn.commit()
        return {"reviews": 0, "error": why}
    rating = info.get("rating") if isinstance(info.get("rating"), dict) else {}
    score = rating.get("score")
    conn.execute("UPDATE review_rating SET score = ?, reviews_count = ?, scored_count = ?, fetched_at = ?, error = '' WHERE account_id = ?",
                 (float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                  _int(rating.get("reviewsCount")) or 0, _int(rating.get("reviewsWithScoreCount")) or 0, now, account_id))
    saved = 0
    for raw in pages:
        review = parse_review(raw)
        if review is not None:
            _save(conn, account_id, review, now)
            saved += 1
    relink(conn, account_id)
    conn.commit()
    return {"reviews": saved, "error": ""}


def due(conn, account_id: int, now: str) -> bool:
    """The scheduled load of the account is due: never tried, or the last try SYNC_MINUTES ago."""
    row = conn.execute("SELECT tried_at FROM review_rating WHERE account_id = ?", (int(account_id),)).fetchone()
    if row is None or not row[0]:
        return True
    try:
        return datetime.fromisoformat(now[:19]) - datetime.fromisoformat(row[0][:19]) >= timedelta(minutes=SYNC_MINUTES)
    except ValueError:
        return True


# ---- what the page shows ------------------------------------------------------------------------------------------------------------

COLUMNS = ("id, account_id, review_id, score, text, created_at, sender_name, item_id, item_title, stage, can_answer, answer_id, answer_text, "
           "answer_status, answer_at, answer_can_remove, order_id, link_kind, link_by, link_at")


def _row(row) -> dict:
    keys = [k.strip() for k in COLUMNS.split(",")]
    found = dict(zip(keys, row))
    for key in ("can_answer", "answer_can_remove"):
        found[key] = bool(found[key])
    return found


def get_review(conn, row_id: int) -> dict:
    row = conn.execute("SELECT %s FROM avito_review WHERE id = ?" % COLUMNS, (int(row_id),)).fetchone()
    if row is None:
        raise ReviewError("Такого отзыва нет.")
    return _row(row)


def list_reviews(conn, account_id: int, limit: int = 200) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM avito_review WHERE account_id = ? ORDER BY created_at DESC, review_id DESC LIMIT ?"
                                          % COLUMNS, (int(account_id), int(limit)))]


def find_reviews(conn, account_ids: List[int], score=None, answered: Optional[bool] = None, link: str = "", text: str = "",
                 limit: int = 30, offset: int = 0, row_id: Optional[int] = None):
    """The list of «Отзывы» (2026-12-03): the reviews of these accounts, newest first, by a score (1–5, or "bad": 1–3), with or without our
    answer, by the link (`link` "confirmed" | "possible" | "none"); `text` is looked for in the review, the name and the ad (in Python: sqlite's lower() knows only
    Latin letters). Returns (the rows of the page, how many were found)."""
    ids = [int(a) for a in account_ids]
    if not ids:
        return [], 0
    where, args = ["account_id IN (%s)" % ",".join("?" * len(ids))], list(ids)
    if score == "bad":
        where.append("score BETWEEN 1 AND 3")
    elif isinstance(score, int):
        where.append("score = ?")
        args.append(score)
    if answered is not None:
        where.append("answer_id IS NOT NULL" if answered else "answer_id IS NULL")
    if link in LINK_FILTERS:
        where.append(LINK_FILTERS[link])
    if row_id is not None:                                              # one review (a link from «Запрошено»)
        where.append("id = ?")
        args.append(int(row_id))
    rows = [_row(r) for r in conn.execute("SELECT %s FROM avito_review WHERE %s ORDER BY created_at DESC, review_id DESC"
                                          % (COLUMNS, " AND ".join(where)), args)]
    needle = str(text or "").strip().casefold()
    if needle:
        rows = [r for r in rows if needle in " ".join((r["text"], r["sender_name"], r["item_title"])).casefold()]
    return rows[max(0, int(offset)):max(0, int(offset)) + int(limit)], len(rows)


LINK_FILTERS = {"confirmed": "link_kind = 'manual' AND order_id IS NOT NULL", "possible": "link_kind = 'possible' AND order_id IS NOT NULL",
                "none": "order_id IS NULL"}


def counts(conn, account_id: int, now: str) -> dict:
    """The numbers of the cards of an account: all, without our answer, new in 7 days, bad (1–3) in 30 days, tied to an order, guessed."""
    at = datetime.fromisoformat(now[:19])
    week, month = (at - timedelta(days=7)).isoformat(timespec="seconds"), (at - timedelta(days=30)).isoformat(timespec="seconds")
    row = conn.execute("SELECT COUNT(*), SUM(answer_id IS NULL), SUM(created_at >= ?), SUM(score BETWEEN 1 AND 3 AND created_at >= ?), "
                       "SUM(order_id IS NOT NULL), SUM(order_id IS NOT NULL AND link_kind = 'possible') FROM avito_review WHERE account_id = ?",
                       (week, month, int(account_id))).fetchone()
    return dict(zip(("total", "unanswered", "week", "bad", "linked", "possible"), [v or 0 for v in row]))


def rating(conn, account_id: int) -> dict:
    row = conn.execute("SELECT score, reviews_count, scored_count, fetched_at, tried_at, error FROM review_rating WHERE account_id = ?",
                       (int(account_id),)).fetchone()
    keys = ("score", "reviews_count", "scored_count", "fetched_at", "tried_at", "error")
    return dict(zip(keys, row)) if row else dict.fromkeys(keys, None)


# ---- the answers -----------------------------------------------------------------------------------------------------------------

def _may_answer(conn, review: dict) -> None:
    if not account_flags(conn, review["account_id"])["answer_on"]:
        raise ReviewError("Ответы на отзывы для этого аккаунта выключены.")


def answer(conn, client, row_id: int, text: str, now: str, author: str) -> int:
    """Our answer to a review through Avito (`client` may write); kept with the review, audited. Returns Avito's id of the answer."""
    review = get_review(conn, row_id)
    _may_answer(conn, review)
    text = str(text or "").replace("\r\n", "\n").strip()
    if not text or len(text) > MAX_ANSWER:
        raise ReviewError("Текст ответа: от 1 до %d знаков." % MAX_ANSWER)
    if review["answer_id"]:
        raise ReviewError("На этот отзыв уже есть ответ: сначала удалите его.")
    if not review["can_answer"]:
        raise ReviewError("Авито не даёт ответить на этот отзыв.")
    try:
        got = client.answer_review(review["review_id"], text)
    except AvitoError as err:
        raise ReviewError("Авито не принял ответ: %s" % (str(err)[:200] or err.status)) from None
    answer_id = _int(got.get("id")) if isinstance(got, dict) else None
    conn.execute("UPDATE avito_review SET answer_id = ?, answer_text = ?, answer_status = ?, answer_at = ?, answer_can_remove = 1, can_answer = 0 "
                 "WHERE id = ?", (answer_id, text, "moderation", (_moment(got.get("createdAt")) if isinstance(got, dict) else "") or now, review["id"]))
    store.write_audit(conn, now, author, AUDIT_ANSWER, {"account_id": review["account_id"], "review": review["review_id"], "text": text[:300]})
    conn.commit()
    return answer_id or 0


def delete_answer(conn, client, row_id: int, now: str, author: str) -> None:
    review = get_review(conn, row_id)
    _may_answer(conn, review)
    if not review["answer_id"]:
        raise ReviewError("У этого отзыва нет нашего ответа.")
    try:
        client.delete_review_answer(review["answer_id"])
    except AvitoError as err:
        raise ReviewError("Авито не удалил ответ: %s" % (str(err)[:200] or err.status)) from None
    conn.execute("UPDATE avito_review SET answer_id = NULL, answer_text = '', answer_status = '', answer_at = '', answer_can_remove = 0, "
                 "can_answer = 1 WHERE id = ?", (review["id"],))
    store.write_audit(conn, now, author, AUDIT_ANSWER_DELETE, {"account_id": review["account_id"], "review": review["review_id"],
                                                               "text": review["answer_text"][:300]})
    conn.commit()


# ---- the link to an order ---------------------------------------------------------------------------------------------------------

def link(conn, row_id: int, order_id: Optional[int], now: str, author: str) -> None:
    """A person ties the review to the order (confirmed); None unties it as «Не тот» (the guess never brings that order back)."""
    review = get_review(conn, row_id)
    if order_id is None:
        if review["order_id"]:
            set_links(conn, "avito", [row_id], "reject", now, author)
        return
    tie(conn, "avito", row_id, int(order_id), now, author)


# ---- the links of the reviews of both sources (2026-12-03): «Верно», «Не тот», a number by hand; one by one and many at once ------------

TABLES = {"avito": "avito_review", "yandex": "yandex_review"}
SOURCE_NAMES = {"avito": "Авито", "yandex": "Яндекс Картах"}
MAX_BULK = 200


def rejected(conn, source: str, review_row: int) -> set:
    return {r[0] for r in conn.execute("SELECT order_id FROM review_link_reject WHERE source = ? AND review = ?", (source, int(review_row)))}


def _brief(conn, source: str, review_row: int) -> Optional[dict]:
    if source == "avito":
        row = conn.execute("SELECT review_id, score, sender_name, order_id, link_kind FROM avito_review WHERE id = ?", (int(review_row),)).fetchone()
    else:
        row = conn.execute("SELECT id, score, author, order_id, link_kind FROM yandex_review WHERE id = ? AND deleted = 0", (int(review_row),)).fetchone()
    return None if row is None else {"review": row[0], "score": row[1], "name": row[2] or "без имени", "order_id": row[3], "link_kind": row[4]}


def _event(conn, order_id: int, source: str, info: dict, what: str, now: str, author: str) -> None:
    from . import orders
    if conn.execute("SELECT 1 FROM order_card WHERE id = ?", (int(order_id),)).fetchone():
        orders.add_event(conn, int(order_id), now, author, "note", "Отзыв на %s (%s, %s ★): %s" % (SOURCE_NAMES[source], info["name"], info["score"], what))


def tie(conn, source: str, review_row: int, order_id: int, now: str, author: str) -> None:
    """A person's number: the review is of this order (confirmed); a rejection of that very order is forgotten."""
    info = _brief(conn, source, review_row)
    if info is None:
        raise ReviewError("Такого отзыва нет.")
    if not conn.execute("SELECT 1 FROM order_card WHERE id = ?", (int(order_id),)).fetchone():
        raise ReviewError("Заказа №%s нет в панели." % order_id)
    conn.execute("DELETE FROM review_link_reject WHERE source = ? AND review = ? AND order_id = ?", (source, int(review_row), int(order_id)))
    conn.execute("UPDATE %s SET order_id = ?, link_kind = 'manual', link_by = ?, link_at = ? WHERE id = ?" % TABLES[source],
                 (int(order_id), author, now, int(review_row)))
    if info["order_id"] and info["order_id"] != order_id:
        _event(conn, info["order_id"], source, info, "привязка снята (отзыв привязан к заказу №%d)" % order_id, now, author)
    _event(conn, order_id, source, info, "привязан к этому заказу вручную", now, author)
    store.write_audit(conn, now, author, AUDIT_LINK, {"source": source, "review": info["review"], "order": order_id, "was": info["order_id"],
                                                      "how": "manual"})
    conn.commit()


def set_links(conn, source: str, review_rows: List[int], action: str, now: str, author: str) -> int:
    """«Верно» (action "confirm": a guessed order becomes confirmed) or «Не тот» ("reject": the order is taken off and never guessed for the
    review again) for one review or many (at most MAX_BULK). A review without a link (or confirming a confirmed one) is passed. Each change
    is written to the journal of its order and to the audit. Returns how many changed."""
    if action not in ("confirm", "reject"):
        raise ReviewError("Неизвестное действие.")
    changed = 0
    for row in list(dict.fromkeys(int(r) for r in review_rows))[:MAX_BULK]:
        info = _brief(conn, source, row)
        if info is None or not info["order_id"]:
            continue
        if action == "confirm":
            if info["link_kind"] != "possible":
                continue
            conn.execute("UPDATE %s SET link_kind = 'manual', link_by = ?, link_at = ? WHERE id = ?" % TABLES[source], (author, now, row))
            _event(conn, info["order_id"], source, info, "привязка к этому заказу подтверждена", now, author)
        else:
            conn.execute("INSERT OR IGNORE INTO review_link_reject (source, review, order_id, at, author) VALUES (?,?,?,?,?)",
                         (source, row, info["order_id"], now, author))
            conn.execute("UPDATE %s SET order_id = NULL, link_kind = 'rejected', link_by = ?, link_at = ? WHERE id = ?" % TABLES[source],
                         (author, now, row))
            _event(conn, info["order_id"], source, info, "привязка к этому заказу снята («не тот заказ»)", now, author)
        store.write_audit(conn, now, author, AUDIT_LINK, {"source": source, "review": info["review"], "order": info["order_id"] if action == "confirm" else None,
                                                          "was": info["order_id"], "how": action})
        changed += 1
    conn.commit()
    return changed


def reviewed(conn, order_ids: List[int], chat: Optional[dict]) -> bool:
    """The client left a review already: one (of Avito or Yandex Maps) is tied to an order of `order_ids` (by a person or the guess), or one of the chat's account
    has the chat's ad and the client's name."""
    ids = [int(i) for i in order_ids]
    if ids and conn.execute("SELECT 1 FROM avito_review WHERE order_id IN (%s) LIMIT 1" % ",".join("?" * len(ids)), ids).fetchone():
        return True
    if ids and conn.execute("SELECT 1 FROM yandex_review WHERE deleted = 0 AND order_id IN (%s) LIMIT 1" % ",".join("?" * len(ids)), ids).fetchone():
        return True                                                     # a review on Yandex Maps tied to the order (2026-12-03)
    if chat and chat.get("item_id") and _norm(chat.get("peer_name")):
        name = _norm(chat["peer_name"])
        return any(_norm(r[0]) == name for r in conn.execute("SELECT sender_name FROM avito_review WHERE account_id = ? AND item_id = ?",
                                                              (chat["account_id"], str(chat["item_id"]))))
    return False


# ---- the texts of the answers -----------------------------------------------------------------------------------------------------

def templates(conn) -> List[dict]:
    return [{"id": r[0], "body": r[1]} for r in conn.execute("SELECT id, body FROM review_template WHERE deleted = 0 ORDER BY id")]


def save_template(conn, template_id: Optional[int], body: str, now: str, author: str) -> int:
    body = str(body or "").replace("\r\n", "\n").strip()
    if not body or len(body) > MAX_TEMPLATE:
        raise ReviewError("Текст шаблона: от 1 до %d знаков." % MAX_TEMPLATE)
    if template_id is None:
        template_id = conn.execute("INSERT INTO review_template (body, created_at, author) VALUES (?,?,?)", (body, now, author)).lastrowid
        was = ""
    else:
        row = conn.execute("SELECT body FROM review_template WHERE id = ? AND deleted = 0", (int(template_id),)).fetchone()
        if row is None:
            raise ReviewError("Такого шаблона нет.")
        was = row[0]
        conn.execute("UPDATE review_template SET body = ? WHERE id = ?", (body, int(template_id)))
    store.write_audit(conn, now, author, AUDIT_TEMPLATE, {"id": template_id, "from": was[:300], "to": body[:300]})
    conn.commit()
    return int(template_id)


def delete_template(conn, template_id: int, now: str, author: str) -> None:
    row = conn.execute("SELECT body FROM review_template WHERE id = ? AND deleted = 0", (int(template_id),)).fetchone()
    if row is None:
        raise ReviewError("Такого шаблона нет.")
    conn.execute("UPDATE review_template SET deleted = 1 WHERE id = ?", (int(template_id),))
    store.write_audit(conn, now, author, AUDIT_TEMPLATE, {"id": int(template_id), "from": row[0][:300], "to": "", "deleted": True})
    conn.commit()
