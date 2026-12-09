"""«Шинный калькулятор» of the client's panel (/shop/calc, the owner 2026-12-08): the formulas and the words of the calculator of the
site of Шинтека (web/app/lib/tirecalc.ts and its Calculator.tsx), one to one, for the metric sizes. Pure functions, no database.

    rim = diameter × 25,4;  outer = rim + 2 × width × profile / 100;  sidewall = (outer − rim) / 2;  circumference = π × outer
    revs per km = 1 000 000 / circumference;  rim width, inches = [½ round (width × 0,70 / 25,4), ½ round (width × 0,85 / 25,4)]
    diff % = (outer_b / outer_a − 1) × 100;  clearance = (outer_b − outer_a) / 2;  the speedometer (set for a) at 60/90/110: shown × outer_b / outer_a
    the verdict (decided 01.12): |diff| ≤ 1,5 % — «Оптимально», ≤ 3 % — «Допустимо», more — «Не рекомендуется»

static/shop_calc.js repeats these lines for the result on the fly (the page counts on the server without it); tests/test_shop_calc.py
holds the examples of the site's tests (tirecalc.test.ts) and checks that the script carries the same constants."""
from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

WIDTHS = tuple(range(135, 336, 10))          # 135…335
PROFILES = tuple(range(25, 86, 5))           # 25…85
DIAMETERS = tuple(range(12, 25))             # 12…24
DEFAULT_A = (205, 55, 16)
DEFAULT_B = (215, 55, 16)
SPEEDS = (60, 90, 110)
OK_PCT, ACCEPTABLE_PCT = 1.5, 3.0

VERDICT = {
    "ok": ("Оптимально", "Оптимально: разница в пределах 1,5%"),
    "acceptable": ("Допустимо", "Допустимо: 1,5–3%, проверьте зазоры в арках"),
    "bad": ("Не рекомендуется", "Не рекомендуется: больше 3% — спидометр, ABS и ESP будут ошибаться"),
}
NOTE = ("Калькулятор считает геометрию по номинальным размерам. Он не учитывает арки, тормоза и подвеску конкретной машины — "
        "сверьтесь с допусками производителя автомобиля.")


def _half(x: float) -> float:
    """Math.round(x × 2) / 2 of the site: a half rounds up (never Python's banker's rounding)."""
    return math.floor(x * 2 + 0.5) / 2


def geometry(width: int, profile: int, diameter: int) -> dict:
    rim = diameter * 25.4
    outer = rim + 2 * width * profile / 100
    circumference = math.pi * outer
    return {"sidewall": (outer - rim) / 2, "rim": rim, "outer": outer, "circumference": circumference,
            "revs_per_km": 1_000_000 / circumference, "rim_width": (_half(width * 0.7 / 25.4), _half(width * 0.85 / 25.4))}


def verdict_for(diff_pct: float) -> str:
    d = abs(diff_pct)
    return "ok" if d <= OK_PCT else "acceptable" if d <= ACCEPTABLE_PCT else "bad"


def compare(a: tuple, b: tuple) -> dict:
    ga, gb = geometry(*a), geometry(*b)
    ratio = gb["outer"] / ga["outer"]
    diff = (ratio - 1) * 100
    return {"a": ga, "b": gb, "diff_pct": diff, "verdict": verdict_for(diff), "clearance": (gb["outer"] - ga["outer"]) / 2,
            "speeds": [(shown, shown * ratio) for shown in SPEEDS]}


def parse(args, prefix: str, default: tuple) -> tuple:
    """(width, profile, diameter) of the form (`aw`, `ap`, `ad`; `bw`…): only the values of the lists of the calculator, else the default."""
    out = []
    for key, allowed, dflt in zip("wpd", (WIDTHS, PROFILES, DIAMETERS), default):
        try:
            value = int(str(args.get(prefix + key, "")).strip().upper().lstrip("R"))
        except ValueError:
            value = dflt
        out.append(value if value in allowed else dflt)
    return tuple(out)


def size_name(s: tuple) -> str:
    return "%d/%d R%d" % s


# the numbers as the site writes them (toLocaleString("ru-RU")): a comma, a no-break space in the thousands, «−» for a minus
def _fixed(x: float, digits: int) -> str:
    """Intl.NumberFormat («halfExpand» on the shortest decimal of the number), grouped by a no-break space, a decimal comma."""
    q = Decimal(repr(abs(x))).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    text = "{:,.{}f}".format(q, digits).replace(",", " ").replace(".", ",")
    return ("-" if x < 0 and q else "") + text


def n1(x: float) -> str:
    return _fixed(x, 1)


def n0(x: float) -> str:
    return _fixed(x, 0)


def nd(x: float) -> str:
    text = _fixed(x, 1)
    return text[:-2] if text.endswith(",0") else text


def signed(x: float, f=n1) -> str:
    return "0" if abs(x) < 0.05 else ("+" if x > 0 else "−") + f(abs(x))


def view(a: tuple, b: tuple) -> dict:
    """What the page writes: the verdict, the speeds, the clearance, the table «было / стало / разница» (the site's rows)."""
    c = compare(a, b)
    title, text = VERDICT[c["verdict"]]
    ga, gb = c["a"], c["b"]
    rows = [("Ширина шины, мм", a[0], b[0], n0), ("Высота профиля, мм", ga["sidewall"], gb["sidewall"], n1),
            ("Диаметр диска, мм", ga["rim"], gb["rim"], n1), ("Наружный диаметр, мм", ga["outer"], gb["outer"], n1),
            ("Длина окружности, мм", ga["circumference"], gb["circumference"], n1),
            ("Оборотов на 1 км", ga["revs_per_km"], gb["revs_per_km"], n1)]
    return {"a": a, "b": b, "a_name": size_name(a), "b_name": size_name(b), "verdict": c["verdict"], "verdict_title": title,
            "verdict_text": text, "diff": signed(c["diff_pct"]), "clearance": signed(c["clearance"]),
            "speeds": [(shown, n1(real), signed(real - shown)) for shown, real in c["speeds"]],
            "rows": [(name, f(x), f(y), signed(y - x, f)) for name, x, y, f in rows],
            "rim_a": "–".join(nd(x) for x in ga["rim_width"]), "rim_b": "–".join(nd(x) for x in gb["rim_width"]),
            "catalog": "/shop?w=%d&h=%d&d=%d" % b}
