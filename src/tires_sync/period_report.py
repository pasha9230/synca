"""«Финансы → Отчёт за период» (the owner 2026-12-01, ТЗ «Закрытие недели и месяца»): the week (Monday–Sunday) and the month, as the
owner's own count of a period, made by the panel. The owner and the partner only (panel/routes_period_report).

Nothing here counts money its own way: every figure comes from the counts already in the panel —
- the main figures, the weeks, the tops, the points' sales and refusals, the signals: «Аналитика → Дашборд» (finance_dash.facts / summary /
  signals: the checked periods of an import by their rows, the other days from the panel);
- the split, the payments to the points as an expense, «кто кому сколько»: «Раздел прибыли» (finance_split.compute);
- the points' fee by the rule of their income: order_report.build (as «Выплаты точкам»).

What this module adds:
- the draft (the owner 2026-12-01): the week Monday–Sunday on its Sunday, the month on its last day, once the configured time (20:15
  Moscow by default) has come; a note in the owners' bell and the six cards to the Telegram chats of the settings (`tick`, from the
  hourly orders-tick; no chats set — nothing is sent);
- «Требует решения» (`issues`): what the owner had to find by hand in his own count (no «duplicates»: the owner 2026-12-01 — one
  position for several clients, several orders of one client are normal) — rows without an account, a
  point, a result or tyres, a point not in the panel's list, tyres of a cancelled order sold again (one payment a chain), wheels, merged
  orders, a manual minus of a point, a claim («рекламация») that is not a sale, expenses not entered, the money «на руках» not entered.
  Each one has a link and «Решено» (who, when); a period is closed only with none left open;
- «Закрыть период»: finance_split.close_period of the same days (the same lock of the rows, the same act); a period whose days are all
  in periods closed before (a month of closed weeks) is closed as their summary without a new lock; a period closed only in part — refused;
- «Кто кому сколько» of a closed period: «Выплачено» writes a transfer «Выплата участнику» into the journal (finance_ledger, so the ДДС
  sees it); the points are paid in «Выплаты точкам» as always;
- the cards for a phone (one HTML page, no new dependency), the act .xlsx with the sheets of the owner's file, the history.

A closed report is its snapshot (data_json): it never changes; a correction goes into a later period (finance_split.add_adjust)."""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from . import finance, finance_dash, finance_split
from .finance import FinanceError, _event, _money, _ru_day

KINDS = {"week": "Неделя", "month": "Месяц", "custom": "Свой период"}
SETTINGS_KEY = "period_report_settings"
DEFAULTS = {"draft_time": "20:15", "recipients": []}
MAX_RECIPIENTS = 10
DRAFT_MARK = "period_report_draft:%s:%s"            # app_state: the draft of a period was made (its bell note once)
SYSTEM = "система"
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря")
ARRIVED = ("at_point", "oth", "return_agree", "return_given")   # the tyres came; the result of the chain is still to come
CLAIM = re.compile(r"рекламац", re.I)
WHEELS = re.compile(r"диск", re.I)
CENT = 0.005
CODE_SOLD_OTH, CODE_WHEELS, CODE_CANCEL, CODE_REFUSE = "Б", "Д", "О", "Н"
CODE_MERGED = ("M", "М")                             # the owner's file writes a Latin M; a Cyrillic one is the same


class ReportError(FinanceError):
    """The report cannot be closed, paid or saved; the text says why."""


# ---- the settings ----------------------------------------------------------------------------------------------------------------------

def settings(conn) -> dict:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (SETTINGS_KEY,)).fetchone()
    try:
        data = json.loads(row[0]) if row else {}
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    out = {"draft_time": DEFAULTS["draft_time"], "recipients": []}
    if isinstance(data.get("draft_time"), str) and re.fullmatch(r"\d{2}:\d{2}", data["draft_time"]):
        out["draft_time"] = data["draft_time"]
    if isinstance(data.get("recipients"), list):
        out["recipients"] = [str(x) for x in data["recipients"] if str(x).strip()][:MAX_RECIPIENTS]
    return out


CHAT_ID = re.compile(r"^-?\d{3,20}$")


def check_recipients(conn, text) -> List[str]:
    """«Кому слать карточки»: one a line — a login of the panel (its saved Telegram chat) or a Telegram chat id."""
    from . import users
    out: List[str] = []
    logins = {u["login"] for u in users.list_users(conn)}
    for line in str(text or "").replace(",", "\n").splitlines():
        item = line.strip()
        if not item or item in out:
            continue
        if not CHAT_ID.match(item) and item not in logins:
            raise ReportError("Получатель «%s»: нет такого пользователя панели, и это не номер чата Telegram." % item[:40])
        out.append(item)
    if len(out) > MAX_RECIPIENTS:
        raise ReportError("Получателей не больше %d." % MAX_RECIPIENTS)
    return out


def save_settings(conn, form, now: str, author: str) -> dict:
    text = str(form.get("draft_time") or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ReportError("Время отчёта: ЧЧ:ММ, например 20:15.")
    old = settings(conn)
    new = {"draft_time": "%02d:%02d" % (int(m.group(1)), int(m.group(2))),
           "recipients": check_recipients(conn, form.get("recipients")) if "recipients" in form else old["recipients"]}
    conn.execute("INSERT INTO app_state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (SETTINGS_KEY, json.dumps(new)))
    if new != old:
        _event(conn, now, author, "report", 0, "settings", "Настройки отчёта за период: время %s → %s; получателей карточек %d → %d" % (
            old["draft_time"], new["draft_time"], len(old["recipients"]), len(new["recipients"])))
    return new


# ---- the periods -----------------------------------------------------------------------------------------------------------------------

def _d(day: str) -> date:
    return date.fromisoformat(str(day)[:10])


def span(kind: str, day: str) -> Tuple[str, str]:
    """The week (Monday–Sunday) or the month holding `day`."""
    d = _d(day)
    if kind == "week":
        first = d - timedelta(days=d.weekday())
        return first.isoformat(), (first + timedelta(days=6)).isoformat()
    if kind == "month":
        first = d.replace(day=1)
        nxt = (first + timedelta(days=32)).replace(day=1)
        return first.isoformat(), (nxt - timedelta(days=1)).isoformat()
    raise ReportError("Вид периода: неделя или месяц.")


def check_span(kind: str, start, end) -> Tuple[str, str]:
    if kind not in KINDS:
        raise ReportError("Вид периода: неделя, месяц или свой.")
    start = finance.check_day(start)
    if kind in ("week", "month"):
        return span(kind, start)
    end = finance.check_day(end)
    if start > end:
        start, end = end, start
    if (_d(end) - _d(start)).days > finance_dash.MAX_DAYS:
        raise ReportError("Свой период: не длиннее года.")
    return start, end


def before(kind: str, start: str, end: str) -> Tuple[str, str]:
    """The period to compare with: the week before, the month before, or the same number of days before."""
    if kind == "week":
        return span("week", (_d(start) - timedelta(days=1)).isoformat())
    if kind == "month":
        return span("month", (_d(start) - timedelta(days=1)).isoformat())
    return finance_dash.previous(start, end)


def ru_span(start: str, end: str) -> str:
    a, b = _d(start), _d(end)
    if a.year == b.year:
        return "%d %s – %d %s %d" % (a.day, MONTHS[a.month - 1], b.day, MONTHS[b.month - 1], b.year)
    return "%d %s %d – %d %s %d" % (a.day, MONTHS[a.month - 1], a.year, b.day, MONTHS[b.month - 1], b.year)


def parts(kind: str, start: str, end: str) -> List[Tuple[str, str]]:
    """The lines «по неделям / дням»: a week report by its days; a longer one by its weeks cut at its edges, so they sum to the period."""
    a, b = _d(start), _d(end)
    out = []
    if kind == "week":
        while a <= b:
            out.append((a.isoformat(), a.isoformat()))
            a += timedelta(days=1)
        return out
    while a <= b:
        last = min(a + timedelta(days=6 - a.weekday()), b)
        out.append((a.isoformat(), last.isoformat()))
        a = last + timedelta(days=1)
    return out


# ---- «Требует решения» ------------------------------------------------------------------------------------------------------------------

def _norm(text) -> str:
    return " ".join(str(text or "").replace("ё", "е").replace("Ё", "Е").lower().split())


def _done(conn) -> Dict[str, dict]:
    return {r[0]: {"by": r[1], "at": r[2]} for r in conn.execute("SELECT key, done_by, done_at FROM period_issue_done")}


def set_done(conn, key: str, title: str, done: bool, now: str, author: str) -> None:
    key = str(key or "").strip()[:200]
    if not key:
        raise ReportError("Не указан пункт.")
    title = " ".join(str(title or "").split())[:300]
    if done:
        cur = conn.execute("INSERT OR IGNORE INTO period_issue_done (key, title, done_by, done_at) VALUES (?,?,?,?)", (key, title, author, now))
        if cur.rowcount:
            _event(conn, now, author, "report", 0, "issue", "Требует решения — решено: %s" % (title or key))
    else:
        cur = conn.execute("DELETE FROM period_issue_done WHERE key = ?", (key,))
        if cur.rowcount:
            _event(conn, now, author, "report", 0, "issue", "Требует решения — снова открыто: %s" % (title or key))


def _issue(key, kind, level, title, text, link="", link_text="") -> dict:
    return {"key": key, "kind": kind, "level": level, "title": title, "text": text, "link": link, "link_text": link_text}


def _file_issues(conn, start: str, end: str, points: set) -> List[dict]:
    """The rows of the checked periods (finance_verified_row) of the days."""
    out = []
    for b in finance_split.imports(conn):
        if b["start"] > end or b["end"] < start:
            continue
        rows = [r for r in finance_split.verified_rows(conn, b["id"]) if start <= r["day"] <= end]
        link, link_text = "/finance/split/import/%d" % b["id"], "строки проверенного периода"

        def where(r):
            return "строка %d, %s, %s %s %s, %s шт" % (r["line"], _ru_day(r["day"]), r["brand"], r["size"], r["model"], r["qty"])
        by_point: Dict[str, List[dict]] = {}
        for r in rows:
            code = (r["code"] or "").strip()
            if not r["account"]:
                out.append(_issue("noacc:f%d:%d" % (b["id"], r["line"]), "noacc", "warn", "Без аккаунта", where(r), link, link_text))
            if not r["point"] and r["result"] and r["result"] != "Отмена" and code not in CODE_MERGED:
                out.append(_issue("nopoint:f%d:%d" % (b["id"], r["line"]), "nopoint", "warn", "Без точки", where(r), link, link_text))
            if not r["result"]:
                out.append(_issue("noresult:f%d:%d" % (b["id"], r["line"]), "noresult", "warn", "Без итога", where(r), link, link_text))
            if not r["qty"]:
                out.append(_issue("zero:f%d:%d" % (b["id"], r["line"]), "zero", "warn", "0 шт", where(r) + " — строка без шин.", link, link_text))
            if r["point"] and points and _norm(r["point"]) not in points:
                by_point.setdefault(r["point"], []).append(r)
            if code == CODE_WHEELS or WHEELS.search(r["brand"] + " " + r["model"]):
                out.append(_issue("wheels:f%d:%d" % (b["id"], r["line"]), "wheels", "info", "Не шины (диски)",
                                  where(r) + "; точке к оплате %d шт. Решение администратора 30.11: точке платим — проверьте." % r["pay_qty"],
                                  link, link_text))
            if code in CODE_MERGED or _norm(r["result"]).startswith("объедин"):
                out.append(_issue("merged:f%d:%d" % (b["id"], r["line"]), "merged", "info", "Объединённый заказ",
                                  where(r) + " — проверьте, что шины посчитаны в заказе, с которым объединён, один раз.", link, link_text))
            if CLAIM.search(r["model"] + " " + r["brand"]):
                out.append(_issue("claim:f%d:%d" % (b["id"], r["line"]), "claim", "warn", "Замена по рекламации — не продажа",
                                   where(r), link, link_text))
        for point, found in sorted(by_point.items()):
            out.append(_issue("outpoint:f%d:%s" % (b["id"], _norm(point)), "outpoint", "warn", "Точка «%s» не в списке точек панели" % point,
                              "Строк %d, продано %d шт, к оплате точке %d шт. Платить точке или нет?" % (
                                  len(found), sum(r["sold_qty"] for r in found), sum(r["pay_qty"] for r in found)), link, link_text))
        # tyres of a cancelled / refused order sold again from «ОТХ»: one payment to the point for the chain
        lost = [r for r in rows if (r["code"] or "").strip() in (CODE_CANCEL, CODE_REFUSE)]
        for r in rows:
            if (r["code"] or "").strip() != CODE_SOLD_OTH:
                continue
            match = [x for x in lost if (_norm(x["brand"]), _norm(x["size"]), _norm(x["model"])) == (_norm(r["brand"]), _norm(r["size"]), _norm(r["model"]))
                     and x["day"] <= r["day"]]
            if not match:
                continue
            x = max(match, key=lambda m: (m["day"], m["line"]))
            double = x["pay_qty"] and r["pay_qty"]
            out.append(_issue("resale:f%d:%d:%d" % (b["id"], x["line"], r["line"]), "resale", "warn" if double else "info",
                              "Повторная продажа шин %s заказа" % ("отменённого" if x["code"].strip() == CODE_CANCEL else "невыкупленного"),
                              "%s (к оплате точке %d шт) → продано с ОТХ: %s (к оплате %d шт). Точке — одна выплата на цепочку%s." % (
                                  where(x), x["pay_qty"], where(r), r["pay_qty"], ": сейчас оплачено дважды" if double else ", двойного счёта нет"),
                              link, link_text))
    return out


def _panel_issues(conn, start: str, end: str, inside, f: dict) -> List[dict]:
    """The orders of the panel on the days outside an import."""
    out = []
    cards = conn.execute("SELECT c.id, c.client_name, c.client_phone, substr(c.created_at, 1, 10), s.code, c.comment, c.tags, c.cancel_reason, "
                         "c.return_reason, p.name FROM order_card c JOIN order_stage s ON s.id = c.stage_id LEFT JOIN point p ON p.id = c.point_id "
                         "WHERE substr(c.created_at, 1, 10) BETWEEN ? AND ?", (start, end)).fetchall()
    items: Dict[int, List[tuple]] = {}
    ids = [c[0] for c in cards]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for oid, goods, name, qty in conn.execute("SELECT order_id, goods_id, name, qty FROM order_item WHERE order_id IN (%s)"
                                                  % ",".join("?" * len(part)), part):
            items.setdefault(oid, []).append((goods, name, qty))

    def order_link(oid):
        return "/orders/%d" % oid, "заказ №%d" % oid
    for c in cards:
        if c[3] < start or inside(c[3]) is not None:
            continue
        oid = c[0]
        link, text = order_link(oid)
        if c[4] in ARRIVED:
            out.append(_issue("noresult:o%d" % oid, "noresult", "info", "Без итога",
                              "Заказ №%d: шины приехали, итога (выдано / невыкуп / возврат) нет — выплата точке по итогу цепочки." % oid, link, text))
        if c[4] in ("done", "shipped") and not sum(int(q or 0) for _, _, q in items.get(oid, [])):
            out.append(_issue("zero:o%d" % oid, "zero", "warn", "0 шт", "Заказ №%d выполнен без шин." % oid, link, text))
        if any(CLAIM.search(str(t or "")) for t in c[5:9]):
            out.append(_issue("claim:o%d" % oid, "claim", "warn", "Замена по рекламации — не продажа",
                              "Заказ №%d: в комментарии или причине — «рекламация». Проверьте, что он не посчитан продажей." % oid, link, text))
        if any(WHEELS.search(str(n or "")) for _, n, _ in items.get(oid, [])) and c[4] in ("done", "shipped"):
            out.append(_issue("wheels:o%d" % oid, "wheels", "info", "Не шины (диски)",
                              "Заказ №%d: в составе диски. Решение администратора 30.11: точке платим — проверьте." % oid, link, text))
    # the panel's sales without an account / a point
    seen = set()
    for r in finance_dash._within(f["sales"], start, end):
        if r.get("file") or not str(r["order"]).startswith("o"):
            continue
        oid = int(r["order"][1:])
        link, text = order_link(oid)
        if r["account"] == "без аккаунта" and ("noacc", oid) not in seen:
            seen.add(("noacc", oid))
            out.append(dict(_issue("noacc:o%d" % oid, "noacc", "warn", "Без канала",
                                   "Продажа заказа №%d не относится ни к одному каналу продажи: укажите канал — продажа посчитается в нём." % oid,
                                   link, text), order=oid))
        if r["point"] == finance_dash.NONE and ("nopoint", oid) not in seen:
            seen.add(("nopoint", oid))
            out.append(_issue("nopoint:o%d" % oid, "nopoint", "warn", "Без точки", "Продажа заказа №%d без точки." % oid, link, text))
    # merged orders, tyres sold again from «ОТХ», a manual minus of a point
    for mid, into, at in conn.execute("SELECT id, into_order, at FROM order_merge WHERE undone_at = '' AND substr(at, 1, 10) BETWEEN ? AND ?",
                                      (start, end)):
        if inside(at[:10]) is None:
            link, text = order_link(into)
            sources = [r[0] for r in conn.execute("SELECT order_id FROM order_merge_source WHERE merge_id = ? ORDER BY position", (mid,))]
            out.append(_issue("merged:o%d" % mid, "merged", "info", "Объединённый заказ",
                              "Заказ №%d собран из №%s — проверьте, что шины посчитаны один раз." % (into, ", №".join(map(str, sources)) or "—"),
                              link, text))
    for oid, frm, at in conn.execute("SELECT DISTINCT i.order_id, i.from_order, i.at FROM order_item_oth i WHERE i.undone_at = '' "
                                     "AND substr(i.at, 1, 10) BETWEEN ? AND ?", (start, end)):
        if inside(at[:10]) is None:
            link, text = order_link(oid)
            out.append(_issue("resale:o%d:%d" % (frm, oid), "resale", "info", "Повторная продажа шин с ОТХ",
                              "Заказ №%d — шины с ОТХ заказа №%d. Точке одна выплата на цепочку (считает правило дохода точек)." % (oid, frm),
                              link, text))
    for adj in conn.execute("SELECT a.id, a.day, a.amount, a.reason, p.name FROM point_adjust a LEFT JOIN point p ON p.id = a.point_id "
                            "WHERE a.amount < 0 AND a.day BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM point_item_fix f WHERE f.point_id = a.point_id "
                            "AND f.item = 'adj:' || a.id AND f.part = 'adj' AND f.undone_at IS NULL)", (start, end)):
        if inside(adj[1]) is None:
            out.append(_issue("minus:adj%d" % adj[0], "minus", "info", "Минус у точки вручную",
                              "Точка «%s», %s: %s (%s). Например «не приехало» — проверьте комплекты." % (adj[4] or "—", _ru_day(adj[1]), _money(adj[2]), adj[3]),
                              "/points/payouts", "Выплаты точкам"))
    return out


def _money_issues(conn, start: str, end: str, inside, f: dict) -> List[dict]:
    """The expenses and «на руках» not entered for the days outside an import (an import holds its own)."""
    days = [(_d(start) + timedelta(days=i)).isoformat() for i in range((_d(end) - _d(start)).days + 1)]
    free = [d for d in days if inside(d) is None]
    if not free:
        return []
    out = []
    data = finance_split.settings(conn)
    expenses = [e for e in finance.list_expenses(conn, start, end) if inside(e["day"]) is None]
    avito = finance_dash.avito_spend(conn, start, end)
    key = "%s:%s" % (start, end)
    for a in data["accounts"]:
        if a.get("kind", "avito") != "avito" or a.get("hidden"):
            continue                                   # «Сайт», own channels, hidden ones: no Avito of their own (2026-12-03)
        has = any(finance_dash.AVITO_ARTICLE.match(e["article"]) and finance_split.target(e, data)[0] == "account"
                  and finance_split.account_of(data, finance_split.target(e, data)[1]) == a["label"] for e in expenses)
        if not has and not avito.get(a["label"]):
            out.append(_issue("noexp:%s:avito:%s" % (key, a["label"]), "noexp", "warn", "Расходы не внесены",
                              "Авито аккаунта «%s» за период не внесено в «Расходы»." % a["label"], "/finance", "Расходы"))
    # «Расходы не внесены?» (the owner 2026-12-07): only an article that repeats — typed in the panel (not of an import, nor on the days of
    # an imported / checked period) in two different months at least; a one-off article is never asked for again
    p_start, p_end = finance_dash.previous(start, end)
    all_inside = finance_dash._inside(finance_split.imports(conn))
    typed = [(e["article"], e["day"][:7]) for e in finance.list_expenses(conn, "2020-01-01", end)
             if e["batch_id"] is None and all_inside(e["day"]) is None]
    months: Dict[str, set] = {}
    for article, month in typed:
        months.setdefault(article, set()).add(month)
    was = {e["article"] for e in finance.list_expenses(conn, p_start, p_end) if e["batch_id"] is None and all_inside(e["day"]) is None}
    was = {a for a in was if len(months.get(a, ())) >= 2} - {finance_split.POINTS_ARTICLE}
    now = {e["article"] for e in expenses}
    for article in sorted(was - now):
        if finance_dash.AVITO_ARTICLE.match(article):
            continue                                   # Avito: by account above
        out.append(_issue("noexp:%s:%s" % (key, _norm(article)), "noexp", "info", "Расходы не внесены?",
                          "В прошлом периоде была статья «%s», в этом записей нет." % article, "/finance", "Расходы"))
    panel_sales = [r for r in finance_dash._within(f["sales"], start, end) if not r.get("file")]
    if panel_sales:
        logins = [l for m in data["members"] for l in m["logins"]]
        got = conn.execute("SELECT COUNT(*) FROM finance_card_receipt WHERE deleted_at = '' AND day BETWEEN ? AND ?", (start, end)).fetchone()[0]
        if not logins:
            out.append(_issue("nohand:%s" % key, "nohand", "warn", "«На руках» не указаны",
                              "У участников раздела не указаны логины: переводы клиентов на карту не попадут в «На руках».",
                              "/finance/split/settings", "Настройки раздела"))
        elif not got:
            out.append(_issue("nohand:%s" % key, "nohand", "warn", "«На руках» не указаны",
                              "За период нет записей «Получено на карту»: деньги клиентов у участников не учтены.", "/finance/card", "Получено на карту"))
    return out


def _share_issues(start: str, end: str, split: Optional[dict]) -> List[dict]:
    """A channel the period's money went to with no shares in «Раздел прибыли» (2026-12-04): the owner sets them, never the code."""
    out = []
    for a in (split or {}).get("no_shares") or []:
        if a["label"] == "без аккаунта":
            continue                                   # the orders «Без канала» say it each, with «указать канал»
        out.append(_issue("noshare:%s:%s:%s" % (start, end, _norm(a["label"])), "noshare", "warn", "Задайте доли канала",
                          "Канал «%s»: долей участников нет — его прибыль %s никому не распределена. Задайте доли в настройках раздела."
                          % (a["label"], _money(a["net"])), "/finance/split/settings", "Настройки раздела"))
    return out


def issues(conn, start: str, end: str, f: Optional[dict] = None, split: Optional[dict] = None) -> List[dict]:
    """«Требует решения» of the days, each with its state «решено» (who, when). `split`: the count of «Раздел прибыли» of the days, if
    there is one (a channel without shares)."""
    if f is None:
        f = finance_dash.facts(conn, start, end)
    batches = [b for b in finance_split.imports(conn) if b["start"] <= end and b["end"] >= start]
    inside = finance_dash._inside(batches)
    points = {_norm(r[0]) for r in conn.execute("SELECT name FROM point")}
    found = _file_issues(conn, start, end, points) + _panel_issues(conn, start, end, inside, f) \
        + _money_issues(conn, start, end, inside, f) + _share_issues(start, end, split)
    done = _done(conn)
    seen, out = set(), []
    for item in found:
        if item["key"] in seen:
            continue
        seen.add(item["key"])
        item["done"] = done.get(item["key"])
        out.append(item)
    order = {"warn": 0, "info": 1}
    out.sort(key=lambda i: (bool(i["done"]), order.get(i["level"], 2), i["kind"], i["key"]))
    return out


# ---- the report ------------------------------------------------------------------------------------------------------------------------

ADDITIVE = ("revenue", "profit", "expenses", "net", "pieces", "orders", "refuse_pieces", "refuse_sum", "cancel_pieces", "cancel_sum", "avito",
            "point_fees", "terms")


def _scaled(got: dict, factor: float) -> dict:
    out = dict(got)
    for k in ADDITIVE:
        if out.get(k) is not None:
            out[k] = round(out[k] * factor, 2)
    return out


def build(conn, kind: str, start: str, end: str) -> dict:
    """The report of the days (see the module): JSON-ready."""
    p_start, p_end = before(kind, start, end)
    a_start, a_end = (_d(start) - timedelta(days=28)).isoformat(), (_d(start) - timedelta(days=1)).isoformat()
    week_before = (_d(end) - timedelta(days=13)).isoformat()
    f = finance_dash.facts(conn, min(p_start, a_start, week_before), end)
    avito_now = finance_dash.avito_with_expenses(f, start, end, finance_dash.avito_spend(conn, start, end))
    avito_old = finance_dash.avito_with_expenses(f, p_start, p_end, finance_dash.avito_spend(conn, p_start, p_end))
    avito_avg = finance_dash.avito_with_expenses(f, a_start, a_end, finance_dash.avito_spend(conn, a_start, a_end))
    shift = finance_split.points_shift(conn, min(p_start, a_start), end)             # the closed days — as they were closed
    fees_now = finance_dash._point_fees(conn, start, end, shift=shift)
    now = finance_dash.summary(f, start, end, None, avito_now, *fees_now)
    old = finance_dash.summary(f, p_start, p_end, None, avito_old, *finance_dash._point_fees(conn, p_start, p_end, shift=shift))
    avg = finance_dash.summary(f, a_start, a_end, None, avito_avg, *finance_dash._point_fees(conn, a_start, a_end, shift=shift))
    # «Доходность по условиям» (the owner 2026-12-01): the orders' line of «Условия расчёта», a figure of its own — «наценка», the net and
    # the split stay as they are; a closed report keeps what it had (its snapshot), nothing is counted again
    terms, terms_accounts = finance_dash.terms_by_account(conn, start, end)
    for got, (a, b) in ((now, (start, end)), (old, (p_start, p_end)), (avg, (a_start, a_end))):
        one = terms if got is now else finance_dash.orders_terms(conn, a, b)
        got["terms"] = one["margin"] if one else None
    avg = _scaled(avg, finance_dash.days_of(start, end) / 28.0)
    cards = finance_dash.compare(now, old)
    for c, a in zip(cards, finance_dash.compare(now, avg)):
        c["avg"], c["avg_delta"], c["avg_rel"], c["avg_good"] = a["before"], a["delta"], a["rel"], a["good"]
    lines = []
    for a, b in parts(kind, start, end):
        got = finance_dash.summary(f, a, b)
        lines.append({"start": a, "end": b, "revenue": got["revenue"], "profit": got["profit"], "expenses": got["expenses"], "net": got["net"],
                      "pieces": got["pieces"], "refuse_pieces": got["refuse_pieces"], "cancel_pieces": got["cancel_pieces"]})
    split, split_error = None, ""
    try:
        split = finance_split.compute(conn, start, end)
    except FinanceError as err:
        split_error = str(err)
    sales = finance_dash._within(f["sales"], start, end)
    point_rows = finance_dash.point_lines(f, start, end, {})
    pay: Dict[str, int] = {}
    for b in finance_split.imports(conn):
        for r in finance_split.verified_rows(conn, b["id"]):
            if start <= r["day"] <= end and r["pay_qty"]:
                pay[r["point"] or finance_dash.NONE] = pay.get(r["point"] or finance_dash.NONE, 0) + int(r["pay_qty"])
    if split:
        for point, n in split["panel_points"].items():
            pay[point] = pay.get(point, 0) + n
    fee_by = {l["point"]: l["fee"] for l in f["report"]["fees"]["lines"]} if f.get("span") == (start, end) else {}
    if not fee_by:
        from . import order_report
        fee_by = {l["point"]: l["fee"] for l in order_report.build(conn, start, end)["fees"]["lines"]}
    # a point with an accrual and no sale (a bonus, a correction) has its row too: the rows add up to the total
    names = list(dict.fromkeys([l["name"] for l in point_rows] + sorted(pay) + sorted(n for n, v in fee_by.items() if abs(v) >= 0.005)))
    by_name = {l["name"]: l for l in point_rows}
    points = []
    for name in names:
        l = by_name.get(name, {"pieces": 0, "revenue": 0.0, "profit": 0.0, "refused": 0, "cancelled": 0, "refuse_pct": None})
        points.append({"name": name, "sold": l["pieces"], "revenue": l["revenue"], "refused": l["refused"], "cancelled": l["cancelled"],
                       "refuse_pct": l["refuse_pct"], "pay": pay.get(name, 0), "fee": round(fee_by.get(name, 0.0), 2)})
    apart = finance_split.points_apart(conn, start, end, shift)
    # an order sold in parts in two periods: its rows are shared by the tyres, the closed count has it whole on the day of its first sale
    rest = round(now["point_fees"] - sum(p["fee"] for p in points) + ((apart["since"] - apart["late"]) if apart else 0.0), 2)
    if abs(rest) < 0.01 or finance_split.points_as_closed(conn, start, end) is None:
        rest = 0.0
    signals = finance_dash.signals(conn, f, start, end, avito_now, avito_old, finance_dash.signal_settings(conn), finance_dash.feed_sizes(conn))
    found = issues(conn, start, end, f, split)
    data_rows = [{"day": r["day"], "account": r["account"], "point": r["point"], "brand": r["brand"], "model": r["model"], "size": r["size"],
                  "pieces": r["pieces"], "revenue": round(r["revenue"], 2), "profit": round(r["profit"], 2), "result": "Продано"} for r in sales]
    data_rows += [{"day": r["day"], "account": r["account"], "point": r["point"], "brand": r["brand"], "model": r["model"], "size": r["size"],
                   "pieces": r["pieces"], "revenue": round(r["amount"], 2), "profit": 0.0, "result": "Невыкуп" if r["kind"] == "refuse" else "Отмена"}
                  for r in finance_dash._within(f["losses"], start, end)]
    data_rows.sort(key=lambda r: (r["day"], r["account"], r["result"]))
    brands = finance_dash.group(sales, "brand", finance_dash.TOP)
    return {"kind": kind, "start": start, "end": end, "days": finance_dash.days_of(start, end), "prev_start": p_start, "prev_end": p_end,
            "avg_start": a_start, "avg_end": a_end, "now": now, "cards": cards, "lines": lines, "split": split, "split_error": split_error,
            "points": points, "points_apart": apart, "points_rest": rest,
            "points_expense": split["by_kind"]["points"] if split else None, "signals": signals, "issues": found,
            "models": finance_dash.group(sales, "model", finance_dash.TOP), "sizes": finance_dash.group([r for r in sales if r["size"] != finance_dash.NONE], "size", finance_dash.TOP),
            "brands": brands, "accounts": finance_dash.account_lines(f, start, end, {}, avito_now), "imported": f["imported"],
            "data": data_rows, "terms": terms, "terms_accounts": terms_accounts}


# ---- the reports kept: drafts, closing, history ----------------------------------------------------------------------------------------

FIELDS = ("id", "kind", "start_day", "end_day", "status", "made_at", "made_by", "period_id", "closed_at", "closed_by")


def _row(r) -> dict:
    out = dict(zip(FIELDS, r))
    out["start"], out["end"] = out.pop("start_day"), out.pop("end_day")
    return out


def history(conn) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM period_report ORDER BY start_day DESC, kind, id DESC" % ", ".join(FIELDS))]


def get(conn, report_id: int) -> Optional[dict]:
    row = conn.execute("SELECT %s, data_json FROM period_report WHERE id = ?" % ", ".join(FIELDS), (report_id,)).fetchone()
    if row is None:
        return None
    out = _row(row[:-1])
    out["data"] = json.loads(row[-1] or "{}")
    return out


def find(conn, kind: str, start: str, end: str) -> Optional[dict]:
    row = conn.execute("SELECT id FROM period_report WHERE kind = ? AND start_day = ? AND end_day = ?", (kind, start, end)).fetchone()
    return get(conn, row[0]) if row else None


def make_draft(conn, kind: str, start: str, end: str, now: str, author: str = SYSTEM) -> Optional[int]:
    """A draft row of the period (once); None when it is there already."""
    cur = conn.execute("INSERT OR IGNORE INTO period_report (kind, start_day, end_day, status, made_at, made_by) VALUES (?,?,?,?,?,?)",
                       (kind, start, end, "draft", now, author))
    if not cur.rowcount:
        return None
    _event(conn, now, author, "report", cur.lastrowid, "draft", "Черновик отчёта: %s %s–%s" % (KINDS[kind].lower(), _ru_day(start), _ru_day(end)))
    return int(cur.lastrowid)


def latest(kind: str, now: datetime, draft_time: str) -> Tuple[str, str]:
    """The last period whose report moment has come: a week on its Sunday, a month on its last day, at `draft_time` (the owner 2026-12-01)."""
    today = now.date()
    late = now.strftime("%H:%M") >= draft_time
    if kind == "week":
        sunday = today - timedelta(days=(today.weekday() + 1) % 7)
        if sunday == today and not late:
            sunday -= timedelta(days=7)
        return span("week", sunday.isoformat())
    start, end = span("month", today.isoformat())
    if end == today.isoformat() and late:
        return start, end
    return span("month", (today.replace(day=1) - timedelta(days=1)).isoformat())


def due(conn, now: datetime) -> List[Tuple[str, str, str]]:
    """The drafts whose moment has come and that are not made yet (only the latest of each kind: nothing older is caught up)."""
    s = settings(conn)
    out = []
    for kind in ("week", "month"):
        start, end = latest(kind, now, s["draft_time"])
        if find(conn, kind, start, end) is None:
            out.append((kind, start, end))
    return out


def tick(conn, now: datetime, box=None, http=None) -> Optional[str]:
    """The hourly tick: the drafts due, a note in the owners' bell and the cards to the Telegram chats of the settings (none set: nothing
    is sent). Returns what was done."""
    made = []
    at = now.isoformat(timespec="seconds")
    for kind, start, end in due(conn, now):
        report_id = make_draft(conn, kind, start, end, at)
        if report_id is not None:
            made.append((report_id, kind, start, end))
    if not made:
        return None
    conn.commit()
    from . import critical, order_alerts
    lines = []
    for report_id, kind, start, end in made:
        text = "Готов черновик отчёта за %s %s–%s: проверьте «Требует решения» и закройте период (Финансы → Отчёт за период)." % (
            "неделю" if kind == "week" else "месяц", _ru_day(start), _ru_day(end))
        critical.note_once(conn, DRAFT_MARK % (kind, start), end, order_alerts.owner_people(conn), text, at, critical.day_later(at))
        try:
            got = send_cards(conn, box, report_id, at, SYSTEM, http=http)
            conn.commit()
            lines.append(got["text"])
        except Exception as err:      # noqa: BLE001 - the draft stays; the cards go again by the button
            conn.rollback()
            lines.append("карточки не отправлены (%s)" % type(err).__name__)
    return "отчёт за период: черновиков %d; %s" % (len(made), "; ".join(lines))


# ---- the cards to Telegram ---------------------------------------------------------------------------------------------------------------

def chats(conn) -> Tuple[List[Tuple[str, str]], List[str]]:
    """The recipients of the settings as [(name, chat id)] and what is wrong with the others (a login without a saved chat)."""
    from . import order_notify
    saved = order_notify.user_chats(conn)
    out, wrong = [], []
    for item in settings(conn)["recipients"]:
        if CHAT_ID.match(item):
            chat = item
        else:
            chat = str(saved.get(item) or "")
            if not chat:
                wrong.append("У пользователя «%s» не сохранён чат Telegram (Настройки → Уведомления)." % item)
                continue
        if chat not in [c for _, c in out]:
            out.append((item, chat))
    return out, wrong


def sends(conn, report_id: int) -> List[dict]:
    names = ("id", "at", "author", "recipient", "sent", "error")
    return [dict(zip(names, r)) for r in conn.execute("SELECT %s FROM period_send WHERE report_id = ? ORDER BY id DESC" % ", ".join(names),
                                                      (report_id,))]


def _log_send(conn, report_id: int, at: str, author: str, recipient: str, sent: int, error: str) -> None:
    conn.execute("INSERT INTO period_send (report_id, at, author, recipient, sent, error) VALUES (?,?,?,?,?,?)",
                 (report_id, at, author, recipient, sent, error[:300]))


def send_cards(conn, box, report_id: int, now: str, author: str, http=None) -> dict:
    """The six cards of the report (a closed one as it was closed, a draft counted now) to each chat of the settings, as pictures; every
    send is in the journal of sends. No chats set: nothing is sent. Returns {"sent", "failed", "text"}."""
    from . import connections, notify, period_cards
    from .secretbox import SecretKeyError
    from .transport import urllib_transport
    kept = get(conn, report_id)
    if kept is None:
        raise ReportError("Такого отчёта нет.")
    try:                                              # «Настройки → Уведомления → Каналы» (2026-12-10): a short line, never raises
        from . import notify_channels, store
        base = (store.get_state(conn, "public_base") or "").rstrip("/")
        notify_channels.fanout(conn, box, "report", "Отчёт за период %s–%s%s.%s" % (
            _ru_day(kept["start"]), _ru_day(kept["end"]), " (закрыт)" if kept["status"] == "closed" else " (черновик)",
            (" " + base + "/finance/report/%d" % report_id) if base else ""), now, http=http or urllib_transport)
    except Exception:                                 # noqa: BLE001
        conn.rollback()
    targets, wrong = chats(conn)
    if not targets:
        return {"sent": 0, "failed": 0, "text": "получатели карточек не заданы — ничего не отправлено"}
    token = ""
    try:
        token = connections.get_secret(conn, box, "telegram", 0, "bot_token") if box is not None else ""
    except SecretKeyError:
        token = ""
    if not token:
        for name, _ in targets:
            _log_send(conn, report_id, now, author, name, 0, "Telegram-бот не настроен")
        return {"sent": 0, "failed": len(targets), "text": "Telegram-бот не настроен — карточки не отправлены"}
    report = kept["data"] if kept["status"] == "closed" else build(conn, kept["kind"], kept["start"], kept["end"])
    pictures = period_cards.images(cards(report), draft=kept["status"] != "closed")
    conn.commit()                                     # no write of the base is held while Telegram answers
    sent = failed = 0
    results = []
    for name, chat in targets:
        done, error = 0, ""
        for caption, jpeg in pictures:
            try:
                notify.send_photo(token, chat, caption, jpeg, http=http or urllib_transport)
                done += 1
            except notify.NotifyError as err:
                error = str(err)
                break
        results.append((name, done, error))
        if error:
            failed += 1
        else:
            sent += 1
    for name, done, error in results:
        _log_send(conn, report_id, now, author, name, done, error)
    _event(conn, now, author, "report", report_id, "send", "Карточки отчёта %s–%s отправлены в Telegram: %d из %d получателей" % (
        _ru_day(kept["start"]), _ru_day(kept["end"]), sent, len(targets)))
    text = "карточки: отправлено %d, не ушло %d" % (sent, failed)
    if wrong:
        text += " (%s)" % " ".join(wrong)
    return {"sent": sent, "failed": failed, "text": text}


def coverage(conn, start: str, end: str, by_month: bool = False) -> Tuple[List[dict], List[Tuple[str, str]]]:
    """The closed periods (finance_period) touching the days, and the open pieces of the days; `by_month` (a week) cuts them at the 1st of
    a month, so a week on the edge of two months is closed as two periods and each month is the sum of its own closed periods (a chosen
    period is not cut: a checked period of an import may cross a month and is counted only whole)."""
    found = [p for p in finance_split.periods(conn) if p["start"] <= end and p["end"] >= start]
    pieces: List[Tuple[str, str]] = []
    d, last = _d(start), _d(end)
    while d <= last:
        day = d.isoformat()
        if not any(p["start"] <= day <= p["end"] for p in found):
            if pieces and pieces[-1][1] == (d - timedelta(days=1)).isoformat() and not (by_month and d.day == 1):
                pieces[-1] = (pieces[-1][0], day)
            else:
                pieces.append((day, day))
        d += timedelta(days=1)
    return found, pieces


SUM_ACC = ("sold", "pay", "revenue", "profit", "own", "points", "common", "adjust", "net")
SUM_PERSON = ("share", "back", "paid", "hand", "result")


def merged(results: List[dict], start: str, end: str) -> dict:
    """The split of several closed periods as one (their sums: what was closed, never counted again)."""
    if len(results) == 1:
        return results[0]
    accounts: Dict[str, dict] = {}
    people: Dict[int, dict] = {}
    for r in results:
        for a in r["accounts"]:
            got = accounts.setdefault(a["label"], dict(a, **{k: 0 for k in SUM_ACC}))
            for k in SUM_ACC:
                got[k] = round(got[k] + a[k], 2)
        for pr_ in r["people"]:
            got = people.setdefault(pr_["id"], dict(pr_, per_account={}, **{k: 0.0 for k in SUM_PERSON}))
            for k in SUM_PERSON:
                got[k] = round(got[k] + pr_.get(k, 0.0), 2)
            for label, v in pr_["per_account"].items():
                got["per_account"][label] = round(got["per_account"].get(label, 0.0) + v, 2)
    for p in people.values():
        p["todo"] = finance_split.todo(p["result"])
    total = {k: round(sum(a[k] for a in accounts.values()), 2) for k in SUM_ACC}
    by_kind = {k: round(sum(r["by_kind"][k] for r in results), 2) for k in ("account", "points", "common")}
    first = results[-1]
    repaid: Dict[str, dict] = {}                                # «Возместить водителю» of every closed period (2026-12-20)
    for r in results:
        for d in r.get("driver_refund") or []:
            got = repaid.setdefault(d["key"], dict(d, amount=0.0, days=[]))
            got["amount"] = round(got["amount"] + d["amount"], 2)
            got["days"] = got["days"] + (d.get("days") or [])
    return {"start": start, "end": end, "driver_refund": list(repaid.values()), "accounts": list(accounts.values()), "total": total, "people": list(people.values()),
            "members": first["members"], "expenses": [e for r in results for e in r["expenses"]],
            "expenses_total": round(sum(r["expenses_total"] for r in results), 2), "by_kind": by_kind, "advances": [], "leftovers": [],
            "ignored": [], "batches": [], "panel_points": {}, "problems": [], "check": 0.0,
            "notes": ["Сумма закрытых периодов: %s." % ", ".join("%s–%s" % (_ru_day(r["start"]), _ru_day(r["end"])) for r in results)]
            + [n for r in results for n in r.get("notes", [])]}


@finance.locked
def close(conn, kind: str, start, end, now: str, author: str) -> int:
    """Closes the open days of the period (finance_split.close_period of each open piece) and keeps the report as it is now; the split of
    the report is then the sum of the closed periods of its days. Nothing left open: the summary of the periods closed before."""
    start, end = check_span(kind, start, end)
    if end >= now[:10]:
        raise ReportError("Период ещё не закончился: закрыть можно с %s." % _ru_day((_d(end) + timedelta(days=1)).isoformat()))
    kept = find(conn, kind, start, end)
    if kept and kept["status"] == "closed":
        raise ReportError("Этот отчёт уже закрыт.")
    report = build(conn, kind, start, end)
    left = [i for i in report["issues"] if not i["done"]]
    if left:
        raise ReportError("Нельзя закрыть: в «Требует решения» осталось %d пунктов. Разберите их и отметьте «Решено»." % len(left))
    found, pieces = coverage(conn, start, end, by_month=kind == "week")
    made = [finance_split.close_period(conn, a, b, now, author, counted=report["split"] if (a, b) == (start, end) else None)
            for a, b in pieces]
    covered = sorted([p["id"] for p in found] + made, key=lambda pid: finance_split.get_period(conn, pid)["start"])
    results = [finance_split.get_period(conn, pid)["result"] for pid in covered]
    report["split"] = merged(results, start, end)
    outside = [r for r in results if r["start"] < start or r["end"] > end]
    if outside:
        report["split"] = dict(report["split"], notes=report["split"]["notes"] + [
            "В закрытые периоды %s входят дни вне этого отчёта: раздел прибыли показан по ним целиком." % ", ".join(
                "%s–%s" % (_ru_day(r["start"]), _ru_day(r["end"])) for r in outside)])
    report["covered"] = covered
    period_id = made[0] if len(made) == 1 else None
    blob = json.dumps(report, ensure_ascii=False)
    if kept:
        conn.execute("UPDATE period_report SET status = 'closed', data_json = ?, period_id = ?, closed_at = ?, closed_by = ? WHERE id = ?",
                     (blob, period_id, now, author, kept["id"]))
        report_id = kept["id"]
    else:
        report_id = int(conn.execute("INSERT INTO period_report (kind, start_day, end_day, status, data_json, made_at, made_by, period_id, closed_at, "
                                     "closed_by) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                     (kind, start, end, "closed", blob, now, author, period_id, now, author)).lastrowid)
    _event(conn, now, author, "report", report_id, "close", "Отчёт закрыт: %s %s–%s; закрыто новых периодов %d%s" % (
        KINDS[kind].lower(), _ru_day(start), _ru_day(end), len(made), " (сводка уже закрытых)" if not made else ""))
    return report_id


# ---- «Кто кому сколько» -----------------------------------------------------------------------------------------------------------------

PAY_ARTICLE = "Выплата участнику"


def settlements(conn, period_ids: Iterable[int]) -> List[dict]:
    """The lines of the closed periods: each participant's result and what is paid of it (period_settle)."""
    out = []
    for pid in [p for p in period_ids if p]:
        period = finance_split.get_period(conn, pid)
        if period is None:
            continue
        rows = conn.execute("SELECT s.id, s.op_id, o.wallet_from, o.wallet_to, o.amount, o.day, s.author, s.at FROM period_settle s "
                            "JOIN finance_op o ON o.id = s.op_id AND o.deleted_at = '' WHERE s.period_id = ? AND s.undone_at = '' "
                            "ORDER BY s.id", (pid,)).fetchall()            # a transfer deleted in the journal pays nothing
        from . import finance_ledger
        pays = [dict(zip(("id", "op_id", "payer", "receiver", "amount", "day", "author", "at"), r)) for r in rows]
        for x in pays:                                    # the wallets as the journal has them now (a transfer edited there counts so)
            x["payer"], x["receiver"] = finance_ledger.member_of(x["payer"]), finance_ledger.member_of(x["receiver"])
        for p in period["result"]["people"]:
            if abs(p["result"]) < 1:
                continue
            gets = p["result"] > 0
            mine = [x for x in pays if (x["receiver"] if gets else x["payer"]) == p["id"]]
            paid = round(sum(x["amount"] for x in mine), 2)
            out.append({"period_id": pid, "start": period["start"], "end": period["end"], "member": p["id"], "name": p["name"], "gets": gets,
                        "amount": round(abs(p["result"]), 2), "paid": paid, "left": round(max(0.0, abs(p["result"]) - paid), 2),
                        "todo": p["todo"], "payments": mine})
    return out


def settle(conn, period_id, member, amount, day, wallet, now: str, author: str, once: str = "") -> int:
    """«Выплачено»: a transfer «Выплата участнику» into the journal (finance_ledger), tied to the line of the closed period.
    `once`: the key of the form (form_once.of), a repeat raises Repeated."""
    from . import finance_ledger, form_once
    form_once.take(conn, once, now)
    try:
        period_id, member = int(period_id), int(member)
    except (TypeError, ValueError):
        raise ReportError("Не указана строка расчёта.")
    line = next((l for l in settlements(conn, [period_id]) if l["member"] == member), None)
    if line is None:
        raise ReportError("Такой строки «кто кому сколько» нет.")
    amount = finance.check_amount(amount)
    if amount - line["left"] > CENT:
        raise ReportError("Сумма больше остатка к выплате (%s)." % _money(line["left"]))
    own = finance_ledger.OWN + str(member)
    other = finance_ledger.check_wallet(conn, wallet)
    if other == own:
        raise ReportError("Выберите другой кошелёк: откуда или куда ушли деньги.")
    mate = finance_ledger.member_of(other)
    twin = next((l for l in settlements(conn, [period_id]) if l["member"] == mate and l["gets"] != line["gets"]), None)
    if twin is not None and amount - twin["left"] > CENT:                # the same transfer pays the other side's line too
        raise ReportError("У %s осталось %s — перевод больше." % (twin["name"], _money(twin["left"])))
    src, dst = (other, own) if line["gets"] else (own, other)
    op_id = finance_ledger.add_op(conn, {"kind": "transfer", "day": day, "amount": amount, "article": PAY_ARTICLE, "from": src, "to": dst,
                                         "comment": "Раздел прибыли %s–%s: %s" % (_ru_day(line["start"]), _ru_day(line["end"]), line["todo"])},
                                  now, author)
    payer, receiver = finance_ledger.member_of(src), finance_ledger.member_of(dst)
    cur = conn.execute("INSERT INTO period_settle (period_id, op_id, payer, receiver, amount, day, author, at) VALUES (?,?,?,?,?,?,?,?)",
                       (period_id, op_id, payer, receiver, amount, finance.check_day(day), author, now))
    _event(conn, now, author, "report", period_id, "paid", "Выплачено по разделу %s–%s: %s, %s" % (
        _ru_day(line["start"]), _ru_day(line["end"]), line["name"], _money(amount)))
    return int(cur.lastrowid)


def unsettle(conn, settle_id, now: str, author: str) -> None:
    """Cancels a «Выплачено»: its transfer is deleted from the journal (finance_ledger.delete_op: refused in a closed period)."""
    from . import finance_ledger
    row = conn.execute("SELECT period_id, op_id, amount FROM period_settle WHERE id = ? AND undone_at = ''", (settle_id,)).fetchone()
    if row is None:
        raise ReportError("Такой выплаты нет (или она уже отменена).")
    if conn.execute("SELECT 1 FROM finance_op WHERE id = ? AND deleted_at = ''", (row[1],)).fetchone():
        finance_ledger.delete_op(conn, row[1], now, author)              # deleted in the journal already: only the mark goes
    conn.execute("UPDATE period_settle SET undone_at = ?, undone_by = ? WHERE id = ?", (now, author, settle_id))
    _event(conn, now, author, "report", row[0], "unpaid", "Выплата отменена: %s" % _money(row[2]))


def corrections(conn, period_ids: Iterable[int]) -> List[dict]:
    ids = [int(p) for p in period_ids if p]
    if not ids:
        return []
    return [dict(zip(finance_split.ADJUST_FIELDS, r)) for r in conn.execute(
        "SELECT %s FROM finance_split_adjust WHERE deleted_at = '' AND period_id IN (%s) ORDER BY day, id"
        % (", ".join(finance_split.ADJUST_FIELDS), ",".join("?" * len(ids))), ids)]


# ---- the act (.xlsx) --------------------------------------------------------------------------------------------------------------------

def act_xlsx(report: dict, closed: Optional[dict] = None) -> bytes:
    """The sheets of the owner's file: «Сводка», «Раздел прибыли», «Расходы» (finance_split.act_book), «Точки», «Аналитика», «Данные».
    «Данные» holds the rows; «Сводка» and «Точки» count from them with formulas."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    bold, head = Font(bold=True), PatternFill("solid", fgColor="DDEBF7")
    money = '#,##0" ₽";-#,##0" ₽"'
    span_text = "%s–%s" % (_ru_day(report["start"]), _ru_day(report["end"]))
    split = report.get("split")
    if split:
        book = finance_split.act_book(dict(split, closed_at=(closed or {}).get("closed_at", ""), closed_by=(closed or {}).get("closed_by", "")))
    else:
        book = openpyxl.Workbook()
        book.active.title = "Раздел прибыли"
        book.active.append([report.get("split_error") or "Раздел прибыли за этот период не посчитан."])
    cell = finance_split._cell
    data = book.create_sheet("Данные")
    cols = ("Дата", "Аккаунт", "Точка", "Бренд", "Модель", "Размер", "Шин, шт", "Сумма, ₽", "Наценка, ₽", "Итог")
    data.append(cols)
    for c in data[1]:
        c.font, c.fill = bold, head
    for r in report["data"]:
        data.append([_ru_day(r["day"]), cell(r["account"]), cell(r["point"]), cell(r["brand"]), cell(r["model"]), cell(r["size"]), r["pieces"],
                     r["revenue"], r["profit"], r["result"]])
    last = max(2, data.max_row)
    rng = lambda col: "Данные!$%s$2:$%s$%d" % (col, col, last)
    for col, width in zip("ABCDEFGHIJ", (12, 14, 16, 14, 28, 12, 9, 14, 14, 11)):
        data.column_dimensions[col].width = width
    ws = book.create_sheet("Сводка", 0)
    ws.append(["Сводка за %s" % span_text])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Считается формулами из листов «Данные» и «Раздел прибыли»."])
    ws.append(["Показатель", "Значение"])
    for c in ws[3]:
        c.font, c.fill = bold, head
    rows = [("Продано шин, шт", "=SUMIF(%s,\"Продано\",%s)" % (rng("J"), rng("G")), "0"),
            ("Оборот — продажи клиентам, ₽", "=SUMIF(%s,\"Продано\",%s)" % (rng("J"), rng("H")), money),
            ("Наценка (валовая прибыль), ₽", "=SUMIF(%s,\"Продано\",%s)" % (rng("J"), rng("I")), money),
            ("Расходы всего, ₽", report["now"]["expenses"], money),
            ("Чистая прибыль, ₽", "=B6-B7", money),
            ("Маржинальность", "=IF(B5=0,0,B6/B5)", "0.0%"),
            ("Чистая рентабельность", "=IF(B5=0,0,B8/B5)", "0.0%"),
            ("Доля расходов в наценке", "=IF(B6=0,0,B7/B6)", "0.0%"),
            ("Невыкуп, шт", "=SUMIF(%s,\"Невыкуп\",%s)" % (rng("J"), rng("G")), "0"),
            ("Отмена, шт", "=SUMIF(%s,\"Отмена\",%s)" % (rng("J"), rng("G")), "0"),
            ("Шин в день", "=B4/%d" % report["days"], "0.0"),
            ("Средняя цена шины, ₽", "=IF(B4=0,0,B5/B4)", money),
            ("Чистая прибыль с шины, ₽", "=IF(B4=0,0,B8/B4)", money)]
    if split:
        rows.append(("   в т.ч. выплаты точкам, ₽", split["by_kind"]["points"], money))
    if "terms" in report["now"]:                     # a report closed before 2026-12-01 has none: it is not counted again
        terms = report.get("terms")
        rows.append(("Бонус + ЕЖ (входит в прибыль), ₽",
                     report["now"]["terms"] if report["now"]["terms"] is not None else "нет условий", money))
        if terms and terms.get("missing"):
            rows.append(("   заказов с позициями без условий", terms["missing"], "0"))
    for name, value, fmt in rows:
        ws.append([name, value])
        ws.cell(ws.max_row, 2).number_format = fmt
    if split:
        ws.append([])
        ws.append(["Кому сколько", "Итог", "Что сделать"])
        for c in ws[ws.max_row]:
            c.font, c.fill = bold, head
        for p in split["people"]:
            ws.append([cell(p["name"]), p["result"], p["todo"]])
            ws.cell(ws.max_row, 2).number_format = money
        for d in split.get("driver_refund") or []:
            ws.append([cell("Водитель %s" % d["name"]), d["amount"], "возместить расходы рейсов"])
            ws.cell(ws.max_row, 2).number_format = money
    if closed:
        ws.append([])
        ws.append(["Период закрыт %s, %s." % (str(closed.get("closed_at", ""))[:16].replace("T", " "), closed.get("closed_by", ""))])
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 32
    pt = book.create_sheet("Точки")
    pt.append(["Точка", "Шин к оплате, шт", "Продано, шт", "Невыкуп, шт", "Отмена, шт", "% невыкупа", "По правилу дохода точек, ₽"])
    for c in pt[1]:
        c.font, c.fill = bold, head
    for i, p in enumerate(report["points"], start=2):
        pt.append([cell(p["name"]), p["pay"], p["sold"], p["refused"], p["cancelled"], "=IF(C%d=0,\"—\",D%d/(C%d+D%d))" % (i, i, i, i), p["fee"]])
        pt.cell(i, 6).number_format = "0.0%"
        pt.cell(i, 7).number_format = money
    n = pt.max_row
    pt.append(["ИТОГО"] + ["=SUM(%s2:%s%d)" % (get_column_letter(c), get_column_letter(c), n) for c in range(2, 6)]
              + ["=IF(C%d+D%d=0,0,D%d/(C%d+D%d))" % ((n + 1,) * 5), "=SUM(G2:G%d)" % n])
    for c in pt[pt.max_row]:
        c.font = bold
    pt.cell(pt.max_row, 6).number_format = "0.0%"
    pt.cell(pt.max_row, 7).number_format = money
    if report.get("points_apart") or report.get("points_rest"):
        apart = report.get("points_apart") or {"since": 0.0, "late": 0.0}
        for name, value in (("Начислено после закрытия — в закрытый расчёт не вошло, ₽", -apart["since"]),
                            ("Учтено корректировками этих дней, ₽", apart["late"]),
                            ("Заказы, проданные частями в двух периодах: начисление — в день первой продажи, ₽", report.get("points_rest")),
                            ("Итого точкам с учётом закрытия, ₽", report["now"]["point_fees"])):
            if not value and not name.startswith("Итого"):
                continue
            pt.append([name] + [None] * 5 + [value])
            pt.cell(pt.max_row, 7).number_format = money
    if report.get("points_expense") is not None:
        pt.append([])
        pt.append(["Выплаты точкам в расходах периода (раздел прибыли), ₽", report["points_expense"]])
        pt.cell(pt.max_row, 2).number_format = money
    pt.column_dimensions["A"].width = 30
    an = book.create_sheet("Аналитика")
    an.append(["По неделям / дням", "Оборот, ₽", "Наценка, ₽", "Расходы, ₽", "Чистая прибыль, ₽", "Шин"])
    for c in an[1]:
        c.font, c.fill = bold, head
    for l in report["lines"]:
        an.append(["%s–%s" % (_ru_day(l["start"]), _ru_day(l["end"])) if l["start"] != l["end"] else _ru_day(l["start"]),
                   l["revenue"], l["profit"], l["expenses"], l["net"], l["pieces"]])
    k = an.max_row
    an.append(["ИТОГО"] + ["=SUM(%s2:%s%d)" % (c, c, k) for c in "BCDEF"])
    for c in an[an.max_row]:
        c.font = bold
    for title, rows in (("Топ моделей", report["models"]), ("Топ размеров", report["sizes"]), ("Бренды", report["brands"])):
        an.append([])
        an.append([title, "Шин", "Оборот, ₽", "Наценка на шину, ₽"])
        for c in an[an.max_row]:
            c.font, c.fill = bold, head
        for r in rows:
            an.append([cell(r["name"]), r["pieces"], r["revenue"], r["profit_per_tyre"]])
    an.append([])
    an.append(["Сигналы", "Что сделать"])
    for c in an[an.max_row]:
        c.font, c.fill = bold, head
    for s in report["signals"]:
        an.append([cell("%s. %s" % (s["title"], s["text"])), cell(s["advice"])])
    an.column_dimensions["A"].width = 50
    for row in an.iter_rows(min_row=2):
        for c in row[1:5]:
            if isinstance(c.value, (int, float)) or (isinstance(c.value, str) and c.value.startswith("=SUM")):
                c.number_format = money if c.column < 6 else "0"
    book.move_sheet("Раздел прибыли", offset=1 - book.sheetnames.index("Раздел прибыли"))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


# ---- the cards for a phone ---------------------------------------------------------------------------------------------------------------

def cards(report: dict) -> dict:
    """What the six cards show (the template period_cards.html draws them)."""
    now = report["now"]
    split = report.get("split")
    expenses = report["now"]["expenses"]
    points = report.get("points_expense") or 0.0
    avito = now.get("avito") or 0.0
    accounts = []
    if split:
        for a in split["accounts"]:
            accounts.append({"label": a["label"], "sold": a["sold"], "profit": a["profit"], "net": a["net"],
                             "per_tyre": round(a["net"] / a["sold"], 2) if a["sold"] else None})
    people = []
    if split:
        names = {m["id"]: m["name"] for m in split["members"]}
        for p in split["people"]:
            shares = []
            for a in split["accounts"]:
                share = a.get("shares", {}).get(p["id"], a.get("shares", {}).get(str(p["id"]), 0))
                if share:
                    shares.append("%s%% аккаунта %s" % (finance_dash._num(share), a["label"]))
            people.append({"name": p["name"] or names.get(p["id"], ""), "result": p["result"], "share": p["share"], "shares": " + ".join(shares),
                           "gets": p["result"] >= 0})
    total_tyres = now["pieces"] + now["refuse_pieces"] + now["cancel_pieces"]
    best = max(report["lines"], key=lambda l: l["net"]) if report["lines"] else None
    return {"has_terms": "terms" in now, "terms": now.get("terms"), "span": ru_span(report["start"], report["end"]), "short": "%s–%s" % (_ru_day(report["start"])[:5], _ru_day(report["end"])),
            "days": report["days"], "now": now, "net_per_day": round(now["net"] / report["days"], 2) if report["days"] else 0,
            "expenses": expenses, "points": points, "avito": avito, "other": round(max(0.0, expenses - points - avito), 2),
            "lines": report["lines"], "lines_max": max([abs(l["revenue"]) for l in report["lines"]] + [1.0]),
            "by_day": report["kind"] == "week", "best": best, "models": report["models"][:5], "brands": report["brands"][:5],
            "sizes": report["sizes"][:5], "points_rows": [p for p in report["points"] if p["name"] != finance_dash.NONE
                                                               and (p["pay"] or p["sold"] or p["refused"] or p["cancelled"])],
            "accounts": accounts, "people": people, "total_tyres": total_tyres}
