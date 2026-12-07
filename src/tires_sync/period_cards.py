"""The six cards of «Отчёт за период» as pictures (the owner 2026-12-01: they go to Telegram). The same figures as the page of the cards
(period_report.cards → period_cards.html), drawn with Pillow (a dependency already, as the receipt: order_receipt) — a white box with
rows on a light background, one JPEG a card, 1080 px wide. Nothing here counts money."""
from __future__ import annotations

import io
from typing import List, Tuple

from .finance import _money

WIDTH, PAD, BOX_PAD = 1080, 64, 44
BG, BOX, LINE, INK, MUTED, SOFT, OK, ERR, BAR = ("#f4f6fa", "#ffffff", "#e3e8ef", "#101828", "#475467", "#98a2b3", "#18794e", "#c01c1c",
                                                 "#2e6fd8")
TITLES = ("Деньги за период", "Шины", "По неделям", "Что продаём", "Точки", "Аккаунты и раздел прибыли")


def _rub(value) -> str:
    """Whole rubles on a card (the page and the act keep the kopecks)."""
    return "—" if value is None else _money(round(value)).replace("−", "− ")


def _pct(value) -> str:
    return "—" if value is None else ("%.1f %%" % value).replace(".", ",")


def specs(c: dict) -> List[dict]:
    """What each card holds: {"title", "sub", "big": (label, value, color, note) | None, "rows": [(label, value, color, indent, bar)]}."""
    n = c["now"]
    out = []
    out.append({"title": TITLES[0], "sub": "%s · %d дн." % (c["span"], c["days"]),
                "big": ("Чистая прибыль", _rub(n["net"]), OK if n["net"] >= 0 else ERR,
                        "%s в день · %s от продаж" % (_rub(c["net_per_day"]), _pct(n["net_margin"]))),
                "rows": [("Продажи клиентам", _rub(n["revenue"]), INK, False, None), ("Наценка (валовая прибыль)", _rub(n["profit"]), INK, False, None)]
                + ([("Бонус и ЕЖ поставщика (уже в наценке)", _rub(c["terms"]) if c["terms"] is not None else "нет условий", MUTED, False, None)]
                   if c.get("has_terms") else []) + [
                         ("Расходы всего", "− " + _rub(c["expenses"]), ERR, False, None), ("выплаты точкам", _rub(c["points"]), MUTED, True, None),
                         ("Авито", _rub(c["avito"]), MUTED, True, None), ("подписки и прочее", _rub(c["other"]), MUTED, True, None),
                         ("Наценка", _pct(n["margin"]), INK, False, None), ("Расходы от наценки", _pct(n["expense_share"]), INK, False, None)]})
    out.append({"title": TITLES[1], "sub": c["span"],
                "big": ("Продано шин", str(n["pieces"]), INK, "%s в день · заказов %d" % (("%.1f" % n["per_day"]).replace(".", ","), n["orders"])),
                "rows": [("Средняя цена шины", _rub(n["avg_price"]), INK, False, None), ("Наценка с шины", _rub(n["profit_per_tyre"]), INK, False, None),
                         ("Чистыми с шины", _rub(n["net_per_tyre"]), OK, False, None),
                         ("Невыкуп", "%d шт · %s" % (n["refuse_pieces"], _pct(n["refuse_pct"]) if n["pieces"] else "— нет продаж за период"), INK, False, None),
                         ("Отмена", "%d шт · %s" % (n["cancel_pieces"], _pct(n["cancel_pct"]) if n["pieces"] else "— нет продаж за период"), INK, False, None)]})
    top = c["lines_max"] or 1.0
    out.append({"title": "По дням" if c["by_day"] else TITLES[2], "sub": "оборот и чистая прибыль", "big": None,
                "rows": [("%s%s · %d шин" % (l["start"][8:10] + "." + l["start"][5:7], ("–" + l["end"][8:10] + "." + l["end"][5:7]) if l["end"] != l["start"] else "",
                                             l["pieces"]), "%s / %s" % (_rub(l["revenue"]), _rub(l["net"])), INK, False, max(0.0, l["revenue"]) / top)
                         for l in c["lines"]]})
    pieces = n["pieces"] or 0
    rows = [("Бренды", "", MUTED, False, None)] + [(b["name"], "%d шт · %d%%" % (b["pieces"], round(100 * b["pieces"] / pieces) if pieces else 0), INK, True, None)
                                                   for b in c["brands"]]
    rows += [("Модели", "", MUTED, False, None)] + [(m["name"], "%d шт" % m["pieces"], INK, True, None) for m in c["models"]]
    rows += [("Размеры", "", MUTED, False, None)] + [(m["name"], "%d шт · %s/шт" % (m["pieces"], _rub(m["profit_per_tyre"])), INK, True, None) for m in c["sizes"]]
    out.append({"title": TITLES[3], "sub": "по проданным шинам", "big": None, "rows": rows})
    rows = []
    for p in c["points_rows"]:
        rows.append((p["name"], "%d шт к оплате" % p["pay"], INK, False, None))
        rows.append(("продано %d · невыкуп %d · отмена %d" % (p["sold"], p["refused"], p["cancelled"]), _pct(p["refuse_pct"]), MUTED, True, None))
    rows.append(("Точкам в расходах периода", _rub(c["points"]), INK, False, None))
    out.append({"title": TITLES[4], "sub": "шины к оплате — по итогу цепочки", "big": None, "rows": rows})
    rows = []
    for a in c["accounts"]:
        rows.append(("Аккаунт %s · %d шин" % (a["label"], a["sold"]), "чистыми %s/шт" % _rub(a["per_tyre"]), INK, False, None))
        rows.append(("наценка %s · чистая %s" % (_rub(a["profit"]), _rub(a["net"])), "", MUTED, True, None))
    for p in c["people"]:
        rows.append((p["name"], ("получает " if p["gets"] else "отдаёт ") + _rub(abs(p["result"])), OK if p["gets"] else ERR, False, None))
    if not rows:
        rows.append(("Раздел прибыли за этот период не посчитан.", "", MUTED, False, None))
    out.append({"title": TITLES[5], "sub": "итог = доля + возврат расходов − переводы на руках", "big": None, "rows": rows})
    return out


def _draw(spec: dict, foot: str, fonts) -> bytes:
    from PIL import Image, ImageDraw
    f_title, f_sub, f_big, f_row, f_row_b, f_small = fonts
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    row_h = 64
    height = PAD + 80 + 50 + 30 + (220 if spec["big"] else 0) + BOX_PAD * 2 + row_h * len(spec["rows"]) + 40 + 60 + PAD
    img = Image.new("RGB", (WIDTH, height), BG)
    d = ImageDraw.Draw(img)
    y = PAD
    d.text((PAD, y), spec["title"], font=f_title, fill=INK)
    y += 80
    d.text((PAD, y), spec["sub"], font=f_sub, fill=MUTED)
    y += 80
    inner = WIDTH - 2 * PAD - 2 * BOX_PAD
    if spec["big"]:
        label, value, color, note = spec["big"]
        d.rounded_rectangle((PAD, y, WIDTH - PAD, y + 200), radius=24, fill=BOX, outline=LINE, width=2)
        d.text((PAD + BOX_PAD, y + 24), label, font=f_sub, fill=MUTED)
        d.text((PAD + BOX_PAD, y + 66), value, font=f_big, fill=color)
        d.text((PAD + BOX_PAD, y + 154), note, font=f_small, fill=MUTED)
        y += 220
    top = y
    d.rounded_rectangle((PAD, top, WIDTH - PAD, top + BOX_PAD * 2 + row_h * len(spec["rows"])), radius=24, fill=BOX, outline=LINE, width=2)
    y = top + BOX_PAD
    for label, value, color, indent, bar in spec["rows"]:
        x = PAD + BOX_PAD + (28 if indent else 0)
        font = f_row if indent or color == MUTED else f_row_b
        vw = probe.textlength(value, font=f_row_b) if value else 0
        room = inner - (28 if indent else 0) - vw - 24
        text = label
        while text and probe.textlength(text, font=font) > room:
            text = text[:-2] + "…" if len(text) > 2 else ""
        d.text((x, y), text, font=font, fill=MUTED if indent else INK)
        if value:
            d.text((WIDTH - PAD - BOX_PAD - vw, y), value, font=f_row_b, fill=color)
        if bar is not None:
            d.rounded_rectangle((x, y + 44, x + max(6, int(inner * bar)), y + 52), radius=4, fill=BAR)
        y += row_h
    d.text((PAD, height - PAD - 20), foot, font=f_small, fill=SOFT)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)
    return out.getvalue()


def images(c: dict, draft: bool = False) -> List[Tuple[str, bytes]]:
    """[(caption, jpeg)] of the six cards. order_receipt.ReceiptError when the server has no font with Russian letters."""
    from .order_receipt import _font
    fonts = (_font(56, True), _font(34), _font(84, True), _font(34), _font(34, True), _font(28))
    cards = specs(c)
    out = []
    for i, spec in enumerate(cards, start=1):
        caption = "%s · %s · %d/%d%s" % (spec["title"], c["short"], i, len(cards), " · черновик" if draft else "")
        out.append((caption, _draw(spec, "Период %s · %d/%d%s" % (c["short"], i, len(cards), " · черновик" if draft else ""), fonts)))
    return out

