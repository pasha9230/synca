"""«Закрыть период по шагам» (the owner 2026-12-24: he does not remember how a period is closed; decisions.md 2026-12-24): one page checks,
top to bottom, what must be right before «Раздел прибыли» closes a period — the period itself, «Повтор импорта», the recount of the sales
by the terms (ЕЖ), the problems of the count, the owner's own net profit against the panel's — and closes it with the existing
`finance_split.close_period` only when every step is ✓. The server checks every step again on «Закрыть»; nothing here counts money of its own.

MATCH (1 ₽) is the rounding of kopecks between the owner's table and the panel, not a rule of the business: a constant of the comparison."""
from __future__ import annotations

from typing import List, Optional

from . import finance, finance_split as fs, import_link, terms_recount

MATCH = 1.0                       # ₽: the owner's net and the panel's are «the same» within the rounding


def parse_mine(value) -> Optional[float]:
    """The owner's own net profit as typed: «233 245», «233245,50», «-1 200 ₽»; empty or not a number — None."""
    text = str(value or "").replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace("₽", "").replace("р.", "").strip()
    text = text.replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if abs(number) < 1e12 else None


def _step(key: str, title: str, ok: bool, text: str, fix: str = "", fix_text: str = "Исправить") -> dict:
    return {"key": key, "title": title, "ok": bool(ok), "text": text, "fix": fix, "fix_text": fix_text}


def check(conn, start: str, end: str, mine_raw, today: str = "") -> dict:
    """{"start", "end", "steps": [{key, title, ok, text, fix, fix_text}], "ready" (every step ✓), "result" (compute or None), "net",
    "sold", "points", "mine", "diff", "closed" (this very period closed already or None: then the one step and the numbers are the saved
    ones of the closing, nothing is counted)}. Reading only."""
    back = "?from=%s&to=%s" % (start, end)
    steps: List[dict] = []
    out = {"start": start, "end": end, "steps": steps, "ready": False, "result": None, "net": None, "sold": None, "points": None,
           "mine": parse_mine(mine_raw), "diff": None, "closed": None}
    # 1. the period
    try:
        start, end = fs.check_period(start, end)
        out["start"], out["end"] = start, end
        back = "?from=%s&to=%s" % (start, end)
    except finance.FinanceError as err:
        steps.append(_step("period", "Период выбран", False, "Выберите даты «С» и «По»: %s" % err))
        return out
    closed = [p for p in fs.periods(conn) if p["start"] <= end and p["end"] >= start]
    same = next((p for p in closed if p["start"] == start and p["end"] == end), None)
    out["closed"] = same
    if same:
        # this very period is closed (the coordinator for the owner 2026-12-26: right after the closing the page counted the period anew —
        # another net, «точкам 0 ₽» — under ✗): a closed period shows what was saved at the closing and nothing is counted again
        saved = (fs.get_period(conn, same["id"]) or {}).get("result") or {}
        total = saved.get("total") or {}
        out["result"] = saved or None
        out["net"], out["sold"], out["points"] = total.get("net"), total.get("sold"), total.get("points")
        steps.append(_step("period", "Период закрыт", True, "Период %s–%s уже закрыт: ниже цифры, с которыми он закрыт. Закрывать второй "
                           "раз не нужно." % (finance._ru_day(start), finance._ru_day(end)),
                           "/finance/split/period/%d" % same["id"], "Открыть закрытый расчёт"))
        return out
    elif closed:
        p = closed[0]
        steps.append(_step("period", "Период выбран", False, "Даты задевают уже закрытый период %s–%s. Начните период со дня после %s." % (
            finance._ru_day(p["start"]), finance._ru_day(p["end"]), finance._ru_day(p["end"])), "/finance/split", "Закрытые периоды"))
    elif today and end >= today:
        # a day not over yet (the review 2026-12-26): what the points earn on it after the closing (an order arrives, is given back in the
        # evening) lies in «Выплаты точкам» of a closed day and in the profit of no period — as period_report.close refuses it
        from datetime import date, timedelta
        last = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
        steps.append(_step("period", "Период выбран", False, "Период ещё не закончился: «По» — не позже вчерашнего дня (%s). За сегодня "
                           "ещё могут прийти продажи и начисления точкам, в закрытый период они уже не попадут." % finance._ru_day(last)))
    else:
        steps.append(_step("period", "Период выбран", True, "%s–%s, с закрытыми периодами не пересекается." % (
            finance._ru_day(start), finance._ru_day(end))))
    # 2. «Повтор импорта»: a row waiting for the owner's choice may hide or double a sale of any later period — every open row counts
    try:
        waiting = len(import_link.links(conn)["open"])
    except Exception:                    # noqa: BLE001 - the tie cannot be read: not ✓ (never close on what was not checked)
        waiting = -1
    if waiting == 0:
        steps.append(_step("import", "Повтор импорта разобран", True, "Нет строк импорта, которые ждут вашего решения."))
    elif waiting > 0:
        steps.append(_step("import", "Повтор импорта разобран", False,
                           "%d строк(и) импорта ждут решения: панель не знает, какой это заказ, и может посчитать шины дважды. "
                           "Откройте «Повтор импорта» и выберите заказ для каждой строки." % waiting, "/finance/split/repeats"))
    else:
        steps.append(_step("import", "Повтор импорта разобран", False, "Не удалось проверить повтор импорта. Откройте страницу и посмотрите.",
                           "/finance/split/repeats"))
    # 3. the recount of the sales by the terms (ЕЖ): a sale of the period still counted by the old terms changes the profit
    try:
        plan = terms_recount.plan(conn)
        rows = [r for r in plan["rows"] if r["day"] <= end]
    except Exception:                    # noqa: BLE001 - as above
        rows = None
    if rows == []:
        steps.append(_step("recount", "Продажи пересчитаны", True, "Все продажи посчитаны по действующим условиям (ЕЖ, бонусы)."))
    elif rows:
        diff = round(sum(r["diff"] for r in rows), 2)
        steps.append(_step("recount", "Продажи пересчитаны", False,
                           "%d продаж(и) ждут пересчёта по новым условиям: %s%s к прибыли. Нажмите «Пересчитать продажи»." % (
                               len(rows), "+" if diff > 0 else "", finance._money(diff)), "/settings/calc-terms/recount"))
    else:
        steps.append(_step("recount", "Продажи пересчитаны", False, "Не удалось проверить пересчёт. Откройте страницу и посмотрите.",
                           "/settings/calc-terms/recount"))
    # 4. the count of «Раздел прибыли» itself
    try:
        result = fs.compute(conn, start, end)
    except finance.FinanceError as err:
        result = None
        steps.append(_step("count", "Расчёт без ошибок", False, str(err), "/finance/split" + back))
    if result is not None:
        out["result"] = result
        out["net"], out["sold"], out["points"] = result["total"]["net"], result["total"]["sold"], result["total"]["points"]
        if result["problems"]:
            steps.append(_step("count", "Расчёт без ошибок", False, " ".join(result["problems"]), "/finance/split/settings"))
        elif not result["members"]:
            steps.append(_step("count", "Расчёт без ошибок", False, "В настройках деления прибыли нет участников — некому делить прибыль.",
                               "/finance/split/settings"))
        else:
            steps.append(_step("count", "Расчёт без ошибок", True, "Доли каналов в порядке, участники есть."))
    # 5. the owner's net against the panel's
    if out["net"] is None:
        steps.append(_step("match", "Чистая сходится с вашей", False, "Сначала исправьте расчёт (шаг 4)."))
    elif out["mine"] is None:
        steps.append(_step("match", "Чистая сходится с вашей", False,
                           "Впишите чистую прибыль из своей таблицы и нажмите «Проверить»."))
    else:
        out["diff"] = round(out["net"] - out["mine"], 2)
        if abs(out["diff"]) <= MATCH:
            steps.append(_step("match", "Чистая сходится с вашей", True, "Сходится ✓"))
        else:
            steps.append(_step("match", "Чистая сходится с вашей", False,
                               "Не сходится: разница %s. Найдите, откуда разница (продажи, расходы, точки), и исправьте до закрытия." % (
                                   finance._money(abs(out["diff"]))), "/finance/split" + back, "Открыть расчёт"))
    out["ready"] = len(steps) == 5 and all(s["ok"] for s in steps)
    return out
