"""«Отзывы → Яндекс Карты» (the owner 2026-12-03): Yandex gives no API for the reviews of an organisation, so a person types them in — the
point, the author, the score, the day, the text, a link if there is one; edits and deletes them. The rating and the counts of the tab are of
these reviews. The guess «Похоже: заказ №N» as on Avito: one order of this point, in «Выполнено», of a client of this name, that came to
«Выполнено» close to the day of the review; «Верно» / «Не тот» are avito_reviews.set_links (source "yandex"). Our answer on Yandex is only a
mark «ответили в Яндексе» with its text, for the count: nothing is sent anywhere."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple

from . import store
from .avito_reviews import ReviewError, _norm, rejected

AUDIT = "yandex_review"
MAX_TEXT = 4000
BEFORE_DAYS, AFTER_DAYS = 14, 1          # the order came to «Выполнено» at most 14 days before the review (or the day after: a late «Выполнено»)
COLUMNS = ("id, point_id, author, score, day, text, url, answered, answer_text, order_id, link_kind, link_by, link_at, created_at, created_by")


def _row(row, points: dict) -> dict:
    found = dict(zip([c.strip() for c in COLUMNS.split(",")], row))
    found["answered"] = bool(found["answered"])
    found["point_name"] = points.get(found["point_id"], "точка удалена" if found["point_id"] else "без точки")
    return found


def _points(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT id, name FROM point")}


def get(conn, review_id: int) -> dict:
    row = conn.execute("SELECT %s FROM yandex_review WHERE id = ? AND deleted = 0" % COLUMNS, (int(review_id),)).fetchone()
    if row is None:
        raise ReviewError("Такого отзыва нет.")
    return _row(row, _points(conn))


def _clean(conn, data: dict, today: str) -> dict:
    try:
        point_id = int(str(data.get("point_id") or "").strip())
    except ValueError:
        point_id = None
    if point_id is None or not conn.execute("SELECT 1 FROM point WHERE id = ?", (point_id,)).fetchone():
        raise ReviewError("Выберите точку из списка.")
    try:
        score = int(str(data.get("score") or "").strip())
    except ValueError:
        score = 0
    if not 1 <= score <= 5:
        raise ReviewError("Оценка — от 1 до 5.")
    try:
        day = date.fromisoformat(str(data.get("day") or "").strip()[:10])
    except ValueError:
        raise ReviewError("Дата отзыва — в виде ГГГГ-ММ-ДД.") from None
    if day.isoformat() > today[:10]:
        raise ReviewError("Дата отзыва не может быть позже сегодняшней.")
    text = str(data.get("text") or "").replace("\r\n", "\n").strip()
    if len(text) > MAX_TEXT:
        raise ReviewError("Текст отзыва: не длиннее %d знаков." % MAX_TEXT)
    url = str(data.get("url") or "").strip()
    if url and (not url.startswith(("https://", "http://")) or len(url) > 500 or any(ch.isspace() for ch in url)):
        raise ReviewError("Ссылка — адрес, начинающийся с https://, или пусто.")
    return {"point_id": point_id, "author": str(data.get("author") or "").strip()[:200], "score": score, "day": day.isoformat(),
            "text": text, "url": url}


def add(conn, data: dict, now: str, author: str) -> int:
    clean = _clean(conn, data, now)
    review_id = conn.execute("INSERT INTO yandex_review (point_id, author, score, day, text, url, created_at, created_by) VALUES (?,?,?,?,?,?,?,?)",
                             (clean["point_id"], clean["author"], clean["score"], clean["day"], clean["text"], clean["url"], now, author)).lastrowid
    relink(conn, review_id)
    store.write_audit(conn, now, author, AUDIT, {"id": review_id, "what": "add", "point": clean["point_id"], "score": clean["score"]})
    conn.commit()
    return review_id


def update(conn, review_id: int, data: dict, now: str, author: str) -> None:
    get(conn, review_id)
    clean = _clean(conn, data, now)
    conn.execute("UPDATE yandex_review SET point_id = ?, author = ?, score = ?, day = ?, text = ?, url = ? WHERE id = ?",
                 (clean["point_id"], clean["author"], clean["score"], clean["day"], clean["text"], clean["url"], int(review_id)))
    relink(conn, review_id)
    store.write_audit(conn, now, author, AUDIT, {"id": int(review_id), "what": "edit", "point": clean["point_id"], "score": clean["score"]})
    conn.commit()


def delete(conn, review_id: int, now: str, author: str) -> None:
    """Hidden, never erased (the audit keeps what it was)."""
    review = get(conn, review_id)
    conn.execute("UPDATE yandex_review SET deleted = 1 WHERE id = ?", (int(review_id),))
    store.write_audit(conn, now, author, AUDIT, {"id": int(review_id), "what": "delete", "point": review["point_id"], "score": review["score"],
                                                 "text": review["text"][:300]})
    conn.commit()


def set_answer(conn, review_id: int, answered: bool, text: str, now: str, author: str) -> None:
    """«Ответили в Яндексе»: only a mark and our text, for the count; nothing goes to Yandex."""
    get(conn, review_id)
    text = str(text or "").replace("\r\n", "\n").strip()[:MAX_TEXT] if answered else ""
    conn.execute("UPDATE yandex_review SET answered = ?, answer_text = ? WHERE id = ?", (int(bool(answered)), text, int(review_id)))
    store.write_audit(conn, now, author, AUDIT, {"id": int(review_id), "what": "answer" if answered else "unanswer"})
    conn.commit()


def _same_name(author: str, client: str) -> bool:
    """«Алексей В.» is «Алексей Васильев»; «Алексей» is «Алексей»; the full name the same."""
    a, c = _norm(author).replace(".", " ").split(), _norm(client).replace(".", " ").split()
    if not a or not c or a[0] != c[0]:
        return False
    if len(a) == 1:
        return True
    return len(c) > 1 and c[1].startswith(a[1])


def guess_orders(conn, point_id: Optional[int], author: str, day: str) -> List[int]:
    """The orders of this point in «Выполнено» of a client of this name that came there close to the day of the review."""
    try:
        at = date.fromisoformat(day[:10])
    except ValueError:
        return []
    if not point_id or not _norm(author):
        return []
    since, until = (at - timedelta(days=BEFORE_DAYS)).isoformat(), (at + timedelta(days=AFTER_DAYS)).isoformat() + "T23:59:59"
    rows = conn.execute("SELECT c.id, c.client_name FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.role = 'done' "
                        "AND c.point_id = ? AND c.entered_at >= ? AND c.entered_at <= ?", (int(point_id), since, until)).fetchall()
    return sorted(order_id for order_id, name in rows if _same_name(author, name))


def relink(conn, review_id: int) -> None:
    """The guess of one review anew (a person's link stays; an order said «Не тот» of is never guessed again)."""
    row = conn.execute("SELECT point_id, author, day, link_kind, order_id FROM yandex_review WHERE id = ?", (int(review_id),)).fetchone()
    if row is None or row[3] == "manual":
        return
    no = rejected(conn, "yandex", review_id)
    found = [o for o in guess_orders(conn, row[0], row[1], row[2]) if o not in no]
    order_id, kind = (found[0], "possible") if len(found) == 1 else (None, "rejected" if no else "")
    if (row[4], row[3]) != (order_id, kind):                            # written only when it changed (the minute's look calls it too)
        conn.execute("UPDATE yandex_review SET order_id = ?, link_kind = ? WHERE id = ?", (order_id, kind, int(review_id)))


def relink_all(conn) -> None:
    """The guesses of all the reviews not tied by a person (the page: an order may have come to «Выполнено» since)."""
    for (review_id,) in conn.execute("SELECT id FROM yandex_review WHERE deleted = 0 AND link_kind != 'manual'").fetchall():
        relink(conn, review_id)
    conn.commit()


LINK_FILTERS = {"confirmed": "link_kind = 'manual' AND order_id IS NOT NULL", "possible": "link_kind = 'possible' AND order_id IS NOT NULL",
                "none": "order_id IS NULL"}


def find(conn, point_id: Optional[int] = None, view: str = "", link: str = "", text: str = "", limit: int = 30,
         offset: int = 0) -> Tuple[List[dict], int]:
    """The list of the tab, newest first: of a point, «noans» (no mark of our answer) or «bad» (1–3), by the link, by the text or the name."""
    where, args = ["deleted = 0"], []
    if point_id:
        where.append("point_id = ?")
        args.append(int(point_id))
    if view == "noans":
        where.append("answered = 0")
    elif view == "bad":
        where.append("score BETWEEN 1 AND 3")
    if link in LINK_FILTERS:
        where.append(LINK_FILTERS[link])
    points = _points(conn)
    rows = [_row(r, points) for r in conn.execute("SELECT %s FROM yandex_review WHERE %s ORDER BY day DESC, id DESC" % (COLUMNS, " AND ".join(where)),
                                                   args)]
    needle = str(text or "").strip().casefold()
    if needle:
        rows = [r for r in rows if needle in " ".join((r["text"], r["author"], r["point_name"])).casefold()]
    return rows[max(0, offset):max(0, offset) + limit], len(rows)


def stats(conn, now: str) -> dict:
    """The cards of the tab: the score (the mean of the scores), the counts by point and in all."""
    at = datetime.fromisoformat(now[:19]).date()
    week, month = (at - timedelta(days=7)).isoformat(), (at - timedelta(days=30)).isoformat()
    names = _points(conn)
    by_point = {}
    for point_id, n, mean, noans, possible in conn.execute(
            "SELECT point_id, COUNT(*), AVG(score), SUM(answered = 0), SUM(order_id IS NOT NULL AND link_kind = 'possible') FROM yandex_review "
            "WHERE deleted = 0 GROUP BY point_id"):
        by_point[point_id] = {"id": point_id, "name": names.get(point_id, "без точки"), "total": n, "score": mean, "unanswered": noans or 0,
                              "possible": possible or 0}
    row = conn.execute("SELECT COUNT(*), AVG(score), SUM(answered = 0), SUM(day >= ?), SUM(score BETWEEN 1 AND 3 AND day >= ?), "
                       "SUM(order_id IS NOT NULL), SUM(order_id IS NOT NULL AND link_kind = 'possible') FROM yandex_review WHERE deleted = 0",
                       (week, month)).fetchone()
    total = dict(zip(("total", "score", "unanswered", "week", "bad", "linked", "possible"), [v or 0 for v in row]))
    total["score"] = row[1]
    points = [by_point.get(p, {"id": p, "name": n, "total": 0, "score": None, "unanswered": 0, "possible": 0}) for p, n in sorted(names.items(), key=lambda x: x[1])]
    return {"all": total, "points": points}
