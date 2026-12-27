"""What a buyer writes to the bot (bot.py, the owner 2026-12-04 / 2026-12-08), read by plain rules: no model, no paid service.

The size: «205/55 R16», «205/55R16», «205 55 16», «205-55-16», «205/55/16», «205/55» (no radius); the radius alone: «R17», «r 17»,
«на 17», «радиус 17», «17 радиус», «17 дюймов». The season: «зима/зимние», «лето/летние», «всесезон…/круглый год». The studs: «шип…»
(winter, studded), «без шипов / нешип… / липучка / фрикцион…» (winter, not studded). A question about the terms (сроки, доставка,
оплата, гарантия, возврат, скидка, рассрочка, монтаж) is told apart: the bot never answers it itself — a manager does."""
from __future__ import annotations

import re
from typing import Dict, Optional

WIDTH = (125, 395)
PROFILE = (25, 90)
RADIUS = (12, 24)

_SEP = r"\s*[/\\\-xх×*.,\s]\s*"
_FULL = re.compile(r"(?<!\d)(\d{3})" + _SEP + r"(\d{2})(?:" + r"\s*[/\\\-\s]?\s*(?:z?r|zr|р)?\s*" + r"(\d{2}(?:[.,]5)?))?(?![\d])",
                   re.IGNORECASE)
_RADIUS = re.compile(r"(?:(?<![a-zа-яё])(?:r|р)\s*(\d{2})(?!\d)|(?:на|радиус|диаметр|диск)\s*(?:r|р)?\s*(\d{2})(?!\d)"
                     r"|(?<!\d)(\d{2})\s*(?:-?й|-?ый)?\s*(?:радиус|дюйм|\"|”|''))", re.IGNORECASE)
_NO_STUDS = re.compile(r"без\s*шип|нешип|не\s+шип|липучк|фрикцион|velcro", re.IGNORECASE)
_STUDS = re.compile(r"шип", re.IGNORECASE)
_WINTER = re.compile(r"зим|winter", re.IGNORECASE)
_SUMMER = re.compile(r"лет[оан]|летн|summer", re.IGNORECASE)
_ALL = re.compile(r"всесезон|круглый\s*год|круглогод|all\s*season", re.IGNORECASE)
_QUESTION = re.compile(r"срок|когда\s+(?:привез|будет|доставят|придут|получ)|доставк|привез|оплат|предоплат|картой|наличн(?:ыми|ые)|гаранти|"
                       r"возврат|вернуть|обмен|скидк|рассрочк|кредит|монтаж|шиномонтаж|балансир|хранени|самовывоз|адрес|где\s+вы|"
                       r"чек|документ|счёт|счет|ндс|юр\.?\s*лиц", re.IGNORECASE)
_PHONE = re.compile(r"^[\s+()\-\d]{10,20}$")
_HELLO = re.compile(r"^\s*(?:/start|привет|здравств|добрый|начать|старт|меню)", re.IGNORECASE)
_GREETING = re.compile(r"^\s*(?:привет|здравств|добрый)", re.IGNORECASE)     # a greeting proper; «меню», «начать», «старт» — the start


def _num(text: str) -> int:
    return int(float(text.replace(",", ".")))


def _in(value: int, bounds) -> bool:
    return bounds[0] <= value <= bounds[1]


def size(text: str) -> Dict[str, int]:
    """{"width", "profile", "diameter"} found in the text (any of them may be missing)."""
    out: Dict[str, int] = {}
    for found in _FULL.finditer(text or ""):
        width, profile = int(found.group(1)), int(found.group(2))
        if _in(width, WIDTH) and _in(profile, PROFILE):
            out.update(width=width, profile=profile)
            if found.group(3) and _in(_num(found.group(3)), RADIUS):
                out["diameter"] = _num(found.group(3))
            break
    if "diameter" not in out:
        for found in _RADIUS.finditer(text or ""):
            value = next(g for g in found.groups() if g)
            if _in(int(value), RADIUS):
                out["diameter"] = int(value)
                break
    return out


def season(text: str) -> Optional[str]:
    """winter / summer / all, or None (the studs say winter)."""
    text = text or ""
    if _ALL.search(text):
        return "all"
    if _WINTER.search(text) or _STUDS.search(text) or _NO_STUDS.search(text):
        return "winter"
    if _SUMMER.search(text):
        return "summer"
    return None


def studs(text: str) -> Optional[bool]:
    text = text or ""
    if _NO_STUDS.search(text):
        return False
    if _STUDS.search(text):
        return True
    return None


def is_question(text: str) -> bool:
    """A question about the terms the bot never answers (сроки, оплата, гарантия, доставка…)."""
    return bool(_QUESTION.search(text or ""))


def is_phone(text: str) -> bool:
    return bool(_PHONE.match(text or "")) and 10 <= len(re.sub(r"\D", "", text)) <= 15


HELLO_WORDS = 4                         # a greeting is short: «Добрый день!», «Привет», «Меню»


def is_greeting(text: str) -> bool:
    """A greeting proper («привет», «здравствуйте», «добрый день»), not «меню» / «начать» / «старт» / «/start» (the start anew)."""
    return is_hello(text) and bool(_GREETING.match(text or ""))


def is_hello(text: str) -> bool:
    """/start (with or without a mark), or a short greeting alone: «привет», «добрый день», «меню», «начать». A greeting with a size, a
    season, the studs or a question («Привет, нужна зима 205/55 R16») is a request, not a greeting (the map of the bot 2026-12-26)."""
    text = text or ""
    if not _HELLO.match(text):
        return False
    if text.strip().lower().startswith("/start"):
        return True
    if len(text.split()) > HELLO_WORDS:
        return False
    return not size(text) and season(text) is None and studs(text) is None and not is_question(text)


# the topics of «Ответы без менеджера» (the scenario 2026-12-25, bot_setup.TEXTS faq_*): read only when the owner switched them on
TOPICS = (
    ("points", re.compile(r"адрес|где\s+(?:вы|наход|забрать|точк|магазин)|куда\s+(?:ехать|подъехать|приехать)|часы\s+работ|режим\s+работ|"
                          r"во\s+сколько|до\s+скольки|когда\s+работаете|самовывоз", re.IGNORECASE)),
    ("pay", re.compile(r"оплат|предоплат|картой|наличн(?:ыми|ые)", re.IGNORECASE)),
    ("term", re.compile(r"срок|когда\s+(?:привез|будет|доставят|придут|получ|можно\s+забрать)|сколько\s+ждать|как\s+быстро", re.IGNORECASE)),
    ("delivery", re.compile(r"доставк|доставит|доставля|курьер", re.IGNORECASE)),
    ("mount", re.compile(r"монтаж|балансир|переобу", re.IGNORECASE)),
    ("warranty", re.compile(r"гаранти|возврат|вернуть|обмен|брак", re.IGNORECASE)),
    ("year", re.compile(r"год\s+выпуска|какого\s+года|дата\s+(?:выпуска|производства)|свеж", re.IGNORECASE)),
    ("manager", re.compile(r"скидк|рассрочк|кредит|юр\.?\s*лиц|юрлиц|сч[её]т(?!чик)|ндс|безнал|документ|чек\b|хранени", re.IGNORECASE)),
)


def topics(text: str) -> list:
    """The topics of «Ответы без менеджера» the text asks about, in the order of TOPICS."""
    return [name for name, rx in TOPICS if rx.search(text or "")]


def parse(text: str) -> dict:
    """{"size": {...}, "season": .., "studs": .., "question": bool} of one message."""
    return {"size": size(text), "season": season(text), "studs": studs(text), "question": is_question(text)}
