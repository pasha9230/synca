"""«Команда → Новости для панелей» (the owner 2026-12-27): the office tells the points, the B2B clients and the drivers a piece of news; it
opens over the panel of who gets it, once, until the cross, and stays in the bell until its last day. Not «Что нового» (whatsnew.py: the
updates of the panel itself, texts of the code) and not the chats of the team (team_chat.py).

Whom (panel_news_to.kind): GROUPS — «все панели», «наши точки», «все B2B-клиенты», «водители» — and «company» (a B2B company: its points
and its people) are counted at every look, so a new person of the group gets the news while it lasts; «login» is that one person only.
Nobody of the office gets it; a person switched off, deleted or shut out (b2b_groups.resolve) is neither shown nor counted.

When: date_from … date_to, days of Moscow, both included; a news of the future comes by itself on its day (nothing is sent: the pages ask
at every opening). «Снять» = stopped_at; «Удалить» = deleted_at (the row stays, nobody sees it).

Who saw it (panel_news_mark, by the login one signed in with): seen — the screen was opened, closed — the cross. `round`: «Показать снова
всем» adds one, the marks of the rounds before no longer count. The author is told only to the office (created_by, the journal)."""
from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import form_once, store

RIGHT = "panel_news"                                   # functions.FUNCS: who may send (the administrator by default)
GROUPS = {"all": "Все панели", "points": "Наши точки", "b2b": "Все B2B-клиенты", "drivers": "Водители"}
ONE = {"points": "Наша точка", "b2b": "B2B-клиент", "drivers": "Водитель"}      # a person of the group, in the report
ROLE_GROUP = {"point": "points", "client": "b2b", "driver": "drivers"}
TITLE_MAX, SUBTITLE_MAX, BODY_MAX = 120, 200, 4000
MAX_DAYS = 366
TABS = {"active": "Действующие", "planned": "Запланированные", "past": "Прошедшие"}
STATUS = {"active": "действует", "planned": "запланирована", "past": "закончилась", "stopped": "снята"}
BULK = ("stop", "resume", "extend", "delete")
Target = Tuple[str, int, str]                          # (kind, company_id, login)

_COLS = ("id", "title", "subtitle", "body", "date_from", "date_to", "round", "created_at", "created_by", "updated_at", "updated_by", "stopped_at")
_SELECT = "SELECT %s FROM panel_news WHERE deleted_at = ''" % ", ".join(_COLS)
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class NewsError(ValueError):
    """The text is for the office; `field`: the field of the form it is about."""

    def __init__(self, text: str, field: str = ""):
        super().__init__(text)
        self.field = field


# ---- people ------------------------------------------------------------------------------------------------------------------------------

def audience(conn, login: Optional[str] = None) -> List[dict]:
    """Everybody a news may go to now (`login`: that one, if so): {"login", "name", "group", "place", "company_id", "company", "point_id"}."""
    from . import b2b_groups, b2b_methods
    rows = conn.execute("SELECT u.login, r.role, r.point_id, COALESCE(r.display_name, ''), p.name FROM panel_user u "
                        "JOIN panel_user_role r ON r.login = u.login LEFT JOIN point p ON p.id = r.point_id "
                        "WHERE r.active = 1 AND COALESCE(r.deleted_at, '') = '' AND r.role IN ('point', 'client', 'driver')"
                        + ("" if login is None else " AND u.login = ?"), () if login is None else (login,)).fetchall()
    if not rows:
        return []
    partners = b2b_methods.point_ids(conn)                      # the point of a «Пункт B2B-партнёра» is the client's, not ours
    company_of = b2b_groups.companies_of(conn)
    names = {c["id"]: c["name"] for c in b2b_groups.companies(conn)}
    out = []
    for who, role, point_id, name, point in rows:
        person = {"login": who, "name": name.strip() or who, "group": ROLE_GROUP[role], "place": "", "company_id": 0, "company": "", "point_id": None}
        if role == "point":
            if point is None:                                    # its point is no more: the panel is closed to them
                continue
            person.update(place=point if point != person["name"] else "", point_id=point_id, group="b2b" if point_id in partners else "points")
        elif role == "client":
            member = b2b_groups.member(conn, who)
            cid = member["company_id"] if member else company_of.get(who, 0)
            if member and (b2b_groups.resolve(conn, who) or {}).get("blocked"):
                continue
            person.update(company_id=cid, company=names.get(cid, ""), place=b2b_groups.KINDS[member["kind"]] if member else "точка" if cid else "")
        out.append(person)
    return sorted(out, key=lambda p: (p["place"].casefold() if p["group"] == "points" else "", p["name"].casefold(), p["login"]))


def tree(conn, people: Optional[List[dict]] = None) -> List[dict]:
    """The groups for the form: [{"key", "title", "people", "companies": [{"id", "name", "people"}]}]; a group with nobody is left out."""
    people = audience(conn) if people is None else people
    out = []
    for key in ("points", "b2b", "drivers"):
        mine = [p for p in people if p["group"] == key]
        companies: Dict[int, dict] = {}
        for p in mine:
            if p["company_id"]:
                companies.setdefault(p["company_id"], {"id": p["company_id"], "name": p["company"], "people": []})["people"].append(p)
        if mine:
            out.append({"key": key, "title": GROUPS[key], "count": len(mine), "people": [p for p in mine if not p["company_id"]],
                        "companies": sorted(companies.values(), key=lambda c: c["name"].casefold())})
    return out


def _hits(targets: Iterable[Target], person: dict) -> bool:
    for kind, company_id, login in targets:
        if kind == "all" or kind == person["group"] or (kind == "company" and company_id == person["company_id"]) \
                or (kind == "login" and login == person["login"]):
            return True
    return False


def who(targets: Iterable[Target], people: List[dict]) -> List[dict]:
    """Of `people` (audience) those the targets reach."""
    targets = list(targets)
    return [p for p in people if _hits(targets, p)]


def away(values: Iterable[str], people: List[dict], old: Iterable[Target] = ()) -> List[Target]:
    """Of the choice — what the form has nobody to show for now: a group that is empty at the moment, and (`old`: the targets kept) a company
    or a person switched off. An edit keeps them: once back, they see the news again."""
    values, there = {str(v) for v in values}, {p["group"] for p in people}
    companies, logins = {p["company_id"] for p in people}, {p["login"] for p in people}
    out = [(k, 0, "") for k in GROUPS if k != "all" and k in values and k not in there]
    return out + [t for t in old if target_value(t) in values and ((t[0] == "company" and t[1] not in companies) or (t[0] == "login" and t[2] not in logins))]


def clean_targets(values: Iterable[str], people: List[dict], old: Iterable[Target] = ()) -> List[Target]:
    """The choice of the form («all», «points», «company:5», «login:anna») as targets: only what is there now, and nothing twice — a
    company or a person inside a chosen group is that group's. `old`: see away()."""
    values = {str(v) for v in values}
    if "all" in values:
        return [("all", 0, "")]
    groups = [k for k in GROUPS if k in values]
    companies = {p["company_id"]: p["group"] for p in people if p["company_id"]}
    chosen = sorted(c for c, group in companies.items() if "company:%d" % c in values and group not in groups)
    out: List[Target] = [(k, 0, "") for k in groups] + [("company", c, "") for c in chosen]
    out += [("login", 0, p["login"]) for p in people if "login:" + p["login"] in values and not _hits(out, p)]
    return out + [t for t in away(values, people, old) if t not in out]


def target_value(target: Target) -> str:
    kind, company_id, login = target
    return "company:%d" % company_id if kind == "company" else "login:" + login if kind == "login" else kind


def targets_of(conn, news_ids: Iterable[int]) -> Dict[int, List[Target]]:
    ids = [int(i) for i in news_ids]
    out: Dict[int, List[Target]] = {i: [] for i in ids}
    if ids:
        for row in conn.execute("SELECT news_id, kind, company_id, login FROM panel_news_to WHERE news_id IN (%s) ORDER BY rowid"
                                % ",".join("?" * len(ids)), ids):
            out[row[0]].append((row[1], row[2], row[3]))
    return out


def label(conn, targets: Iterable[Target], people: Optional[List[dict]] = None, limit: int = 3) -> str:
    """«Наши точки, компания «Сеть»», «Анна, Борис и ещё 4» — whom, in a line."""
    from . import b2b_groups, users
    names = {p["login"]: p["name"] for p in people or ()}
    words = []
    for kind, company_id, login in targets:
        if kind == "company":
            found = b2b_groups.company(conn, company_id)
            words.append("компания «%s»" % (found["name"] if found else "удалена"))
        else:
            words.append(names.get(login) or users.person_name(conn, login) if kind == "login" else GROUPS.get(kind, kind))
    more = len(words) - limit
    return ", ".join(words[:limit]) + (" и ещё %d" % more if more > 0 else "") if words else "никому"


# ---- reading -----------------------------------------------------------------------------------------------------------------------------

def status_of(row: dict, today: str) -> str:
    if row["stopped_at"]:
        return "stopped"
    return "planned" if row["date_from"] > today else "past" if row["date_to"] < today else "active"


def get(conn, news_id) -> Optional[dict]:
    if not 0 < int(news_id) < 2 ** 63:                          # a number no row can have
        return None
    row = conn.execute(_SELECT + " AND id = ?", (news_id,)).fetchone()
    return dict(zip(_COLS, row)) if row else None


def _marks(conn, ids: List[int]) -> Dict[int, Dict[str, dict]]:
    out: Dict[int, Dict[str, dict]] = {i: {} for i in ids}
    if ids:
        for n, login, seen, seen_round, closed, closed_round in conn.execute(
                "SELECT news_id, login, seen_at, seen_round, closed_at, closed_round FROM panel_news_mark WHERE news_id IN (%s)"
                % ",".join("?" * len(ids)), ids):
            out[n][login] = {"seen_at": seen, "seen_round": seen_round, "closed_at": closed, "closed_round": closed_round}
    return out


def listing(conn, today: str) -> List[dict]:
    """Every news with its status, whom and the counts (of the people who get it now): the soonest to end first, the past ones last first."""
    rows = [dict(zip(_COLS, r)) for r in conn.execute(_SELECT)]
    ids = [r["id"] for r in rows]
    people, targets, marks = audience(conn) if rows else [], targets_of(conn, ids), _marks(conn, ids)
    for r in rows:
        got = who(targets[r["id"]], people)
        mine = [marks[r["id"]].get(p["login"]) for p in got]
        r.update(status=status_of(r, today), to=label(conn, targets[r["id"]], people), total=len(got),
                 seen=sum(1 for m in mine if m and m["seen_round"] >= r["round"]), closed=sum(1 for m in mine if m and m["closed_round"] >= r["round"]))
        r["tab"] = "past" if r["status"] in ("past", "stopped") else r["status"]
    past = sorted((r for r in rows if r["tab"] == "past"), key=lambda r: (r["stopped_at"][:10] or r["date_to"], r["id"]), reverse=True)
    return sorted((r for r in rows if r["tab"] != "past"), key=lambda r: (r["date_from"] if r["tab"] == "planned" else r["date_to"], r["id"])) + past


def report(conn, row: dict) -> List[dict]:
    """Who gets the news now and what they did with it, then the people who saw it and no longer get it (`gone`)."""
    from . import users
    people = who(targets_of(conn, [row["id"]])[row["id"]], audience(conn))
    marks = _marks(conn, [row["id"]])[row["id"]]
    out = []
    for p in people + [{"login": l, "name": users.person_name(conn, l), "group": "", "place": "", "company": "", "gone": True}
                       for l in sorted(set(marks) - {p["login"] for p in people})]:
        m = marks.get(p["login"]) or {"seen_at": "", "seen_round": 0, "closed_at": "", "closed_round": 0}
        seen, closed = m["seen_round"] >= row["round"], m["closed_round"] >= row["round"]
        out.append(dict(p, gone=bool(p.get("gone")), where=" · ".join(x for x in (ONE.get(p["group"], ""), p["company"], p["place"]) if x and x != p["name"]),
                        seen_at=m["seen_at"] if seen else "", closed_at=m["closed_at"] if closed else "",
                        before="" if seen else m["seen_at"], state="closed" if closed else "seen" if seen else "none"))
    return out


def for_people(conn, persons: List[dict], today: str, login: str = "") -> List[dict]:
    """The news lasting today that any of `persons` (rows of audience) gets, the newest first; `fresh`: `login` has not closed it yet."""
    rows = [dict(zip(_COLS, r)) for r in conn.execute(_SELECT + " AND stopped_at = '' AND date_from <= ? AND date_to >= ? ORDER BY date_from DESC, id DESC",
                                                      (today, today))]
    if not rows or not persons:
        return []
    targets = targets_of(conn, [r["id"] for r in rows])
    rows = [r for r in rows if any(_hits(targets[r["id"]], p) for p in persons)]
    marks = _marks(conn, [r["id"] for r in rows]) if login else {}
    keep = ("id", "title", "subtitle", "body", "round", "date_from", "date_to")          # never the author
    return [dict({k: r[k] for k in keep}, fresh=(marks.get(r["id"], {}).get(login) or {"closed_round": 0})["closed_round"] < r["round"]) for r in rows]


def any_now(conn, today: str) -> bool:
    """Something lasts today at all: the cheap question every page asks first."""
    return conn.execute("SELECT 1 FROM panel_news WHERE deleted_at = '' AND stopped_at = '' AND date_from <= ? AND date_to >= ? LIMIT 1",
                        (today, today)).fetchone() is not None


# ---- the marks of a person ---------------------------------------------------------------------------------------------------------------

def mark(conn, row: dict, login: str, shown_round, closed: bool, now: str) -> None:
    """The screen was opened (`closed`: the cross was pressed) by `login`, as the page of `shown_round` showed it: a page of before «Показать
    снова» never closes the new showing. The first time of a round stays."""
    try:
        n = min(max(int(shown_round), 1), row["round"])
    except (TypeError, ValueError):
        n = 1
    conn.execute("INSERT INTO panel_news_mark (news_id, login, seen_at, seen_round) VALUES (?,?,?,?) ON CONFLICT (news_id, login) DO UPDATE SET "
                 "seen_at = excluded.seen_at, seen_round = excluded.seen_round WHERE excluded.seen_round > panel_news_mark.seen_round", (row["id"], login, now, n))
    if closed:
        conn.execute("UPDATE panel_news_mark SET closed_at = ?, closed_round = ? WHERE news_id = ? AND login = ? AND closed_round < ?",
                     (now, n, row["id"], login, n))
    conn.commit()


# ---- the office's writes -----------------------------------------------------------------------------------------------------------------

def _line(value, limit: int, name: str, field: str) -> str:
    text = " ".join(_CONTROL.sub(" ", str(value or "")).split())
    if len(text) > limit:
        raise NewsError("%s: не длиннее %d символов, сейчас %d." % (name, limit, len(text)), field)
    return text


def _day(value, name: str, field: str) -> date:
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        raise NewsError("%s: выберите дату." % name, field) from None


def clean(form, people: List[dict], today: str, old: Optional[dict] = None, kept: Iterable[Target] = ()) -> dict:
    """The news of the form, checked: {"title", "subtitle", "body", "date_from", "date_to", "targets", "again", "ver"}. `old`, `kept`: the row
    edited and its targets now; `ver`: the updated_at the form was opened with."""
    title = _line(form.get("title"), TITLE_MAX, "Заголовок", "title")
    if not title:
        raise NewsError("Заголовок: впишите его.", "title")
    subtitle = _line(form.get("subtitle"), SUBTITLE_MAX, "Подзаголовок", "subtitle")
    body = _CONTROL.sub("", str(form.get("body") or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
    if len(body) > BODY_MAX:
        raise NewsError("Текст: не длиннее %d символов, сейчас %d." % (BODY_MAX, len(body)), "body")
    start, end = _day(form.get("date_from"), "Дата «с»", "date_from"), _day(form.get("date_to"), "Дата «по»", "date_to")
    if end < start:
        raise NewsError("Дата «по» раньше даты «с».", "date_to")
    if end - start > timedelta(days=MAX_DAYS):
        raise NewsError("Срок новости — не больше года.", "date_to")
    if end.isoformat() < today and not (old and old["date_to"] == end.isoformat()):
        raise NewsError("Дата «по» уже прошла: новость никто не увидит.", "date_to")
    kept = list(kept)
    targets = clean_targets(form.getlist("to"), people, kept)
    if not targets or not (who(targets, people) or set(targets) & set(kept)):
        raise NewsError("Выберите, кому показать новость.", "to")
    return {"title": title, "subtitle": subtitle, "body": body, "date_from": start.isoformat(), "date_to": end.isoformat(), "targets": targets,
            "again": form.get("again") == "1", "ver": str(form.get("ver") or "")}


def _tx(conn, work):
    try:
        out = work()
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return out


def _put_targets(conn, news_id: int, targets: List[Target]) -> None:
    conn.execute("DELETE FROM panel_news_to WHERE news_id = ?", (news_id,))
    conn.executemany("INSERT INTO panel_news_to (news_id, kind, company_id, login) VALUES (?,?,?,?)", [(news_id,) + tuple(t) for t in targets])


def create(conn, data: dict, people: List[dict], now: str, author: str, once: str = "") -> int:
    """The news and its journal in one transaction; form_once.Repeated: this very form is written already."""
    def work():
        form_once.take(conn, once, now)
        news_id = conn.execute("INSERT INTO panel_news (title, subtitle, body, date_from, date_to, created_at, created_by) VALUES (?,?,?,?,?,?,?)",
                               (data["title"], data["subtitle"], data["body"], data["date_from"], data["date_to"], now, author)).lastrowid
        _put_targets(conn, news_id, data["targets"])
        store.write_audit(conn, now, author, "panel_news_sent", {"id": news_id, "title": data["title"], "whom": label(conn, data["targets"], people),
                                                                 "people": len(who(data["targets"], people)), "from": data["date_from"], "to": data["date_to"]},
                          commit=False)
        return news_id
    return _tx(conn, work)


def save(conn, news_id: int, data: dict, people: List[dict], now: str, author: str, once: str = "") -> bool:
    """The changes of a news; `again`: everybody sees it anew. False — nothing changed."""
    old = get(conn, news_id)
    if old is None:
        raise NewsError("Такой новости нет: её удалили.")
    before = targets_of(conn, [news_id])[news_id]
    names = {"title": "заголовок", "subtitle": "подзаголовок", "body": "текст", "date_from": "дата «с»", "date_to": "дата «по»"}
    changed = [word for key, word in names.items() if old[key] != data[key]] + (["получатели"] if set(before) != set(data["targets"]) else [])
    if not changed and not data["again"]:
        return False

    def work():
        form_once.take(conn, once, now)
        done = conn.execute("UPDATE panel_news SET title = ?, subtitle = ?, body = ?, date_from = ?, date_to = ?, round = round + ?, updated_at = ?, "
                            "updated_by = ? WHERE id = ? AND deleted_at = '' AND updated_at = ?",
                            (data["title"], data["subtitle"], data["body"], data["date_from"], data["date_to"], 1 if data["again"] else 0, now, author,
                             news_id, data["ver"])).rowcount
        if not done:                                                # deleted or changed by another person since the form was opened
            raise NewsError("Новость тем временем изменили или удалили. Ваша правка не сохранена: откройте новость заново.")
        _put_targets(conn, news_id, data["targets"])
        store.write_audit(conn, now, author, "panel_news_saved", {"id": news_id, "title": data["title"], "changed": changed, "again": data["again"],
                                                                  "whom": label(conn, data["targets"], people)}, commit=False)
        return True
    return _tx(conn, work)


def _said(conn, now: str, author: str, action: str, row: dict, **more) -> None:
    store.write_audit(conn, now, author, action, dict(more, id=row["id"], title=row["title"]), commit=False)


def bulk(conn, ids: Iterable, how: str, now: str, author: str, date_to: str = "") -> Tuple[int, Dict[str, int]]:
    """«Снять», «Вернуть», «Продлить» (`date_to`), «Удалить» of the ticked news: (done, {why: how many were left})."""
    if how not in BULK:
        raise NewsError("Выберите действие.")
    wanted = sorted({int(i) for i in ids if re.fullmatch(r"[0-9]{1,18}", str(i))})
    if not wanted:
        raise NewsError("Не выбрано ни одной новости.")
    today = now[:10]
    until = _day(date_to, "Продлить до", "date_to").isoformat() if how == "extend" else ""
    if until and until < today:
        raise NewsError("Продлить до: эта дата уже прошла.")
    done, left = [], {}

    def skip(why):
        left[why] = left.get(why, 0) + 1

    def work():
        for news_id in wanted:
            row = get(conn, news_id)
            if row is None:
                skip("уже удалена")
                continue
            status = status_of(row, today)
            if how == "stop":
                if status not in ("active", "planned"):
                    skip("уже не показывается")
                    continue
                conn.execute("UPDATE panel_news SET stopped_at = ?, stopped_by = ? WHERE id = ?", (now, author, news_id))
                _said(conn, now, author, "panel_news_stopped", row)
            elif how == "resume":
                if status != "stopped":
                    skip("не снята")
                    continue
                if row["date_to"] < today:
                    skip("срок закончился: сначала измените даты")
                    continue
                conn.execute("UPDATE panel_news SET stopped_at = '', stopped_by = '' WHERE id = ?", (news_id,))
                _said(conn, now, author, "panel_news_resumed", row)
            elif how == "extend":
                if until <= row["date_to"]:
                    skip("новая дата не позже нынешней")
                    continue
                if date.fromisoformat(until) - date.fromisoformat(row["date_from"]) > timedelta(days=MAX_DAYS):
                    skip("срок больше года")
                    continue
                conn.execute("UPDATE panel_news SET date_to = ?, updated_at = ?, updated_by = ? WHERE id = ?", (until, now, author, news_id))
                _said(conn, now, author, "panel_news_extended", row, was=row["date_to"], to=until)
            else:
                conn.execute("UPDATE panel_news SET deleted_at = ?, deleted_by = ? WHERE id = ?", (now, author, news_id))
                _said(conn, now, author, "panel_news_deleted", row)
            done.append(news_id)
    _tx(conn, work)
    return len(done), left
