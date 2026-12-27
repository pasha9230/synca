"""The catalog and the search of the bot-seller (the owner 2026-12-25, a PR of its own; the switch «catalog» of bot_setup, off by default — then
bot.py answers exactly as before). The offers are the bot's own (bot.catalog: the prices and the stock of the channel «Сайт», or of the
channel «Бот» when the owner chose it); the purchase and the supplier never reach a buyer, the stock is told in words.

- the menu under the chat: «Каталог», «Поиск», «Мои заказы», «Связаться» (+ «Партнёрам» only for who came by the link /start partner);
- «Каталог»: the season → the width → the profile → the radius by buttons, each with the number of tyres in stock; the popular sizes of
  the panel, «Мой прошлый размер», «Подбор по машине» (bot_cars, the switch «cars»);
- the list: 5 at a time, «Ещё 5», the order (cheaper / dearer / popular — ordered more often by us), the filters (brand, studs / velcro,
  the price «до …», in stock at a point); the card: the photo, the price of one and of four, the stock in words, the season and the studs,
  «4 шт — в заказ», «Другое кол-во», «Похожие», «Назад к списку». The buttons edit the same message (Out "edit": the transport edits the
  message the button was under, bot.handle gives its id), never a new one;
- the search in plain words: a size written any way, a brand (a typo is forgiven: difflib, the Cyrillic read as Latin), a model, any of
  them together («nokian 205/55 16 шипы»); nothing — «такого сейчас нет» and the near variants (without the model, the studs, the season,
  the brand, then the near sizes, said to be another size); not understood — said so;
- no dead end: «Оставить заявку» (the next text to the manager in Telegram, bot_ask — when «ask» is on), «Позвоните мне» (a task to call),
  the phone and the link of the request on the site (the panel; empty — not shown).

Callback data «c:…» (≤ 64 bytes). The state of the dialog: state["cat"] = {"q": the query, "f": the filters, "sort", "off", "view",
"ids", "title"}; state["last_size"] — «Мой прошлый размер»."""
from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Dict, List, Optional

from . import bot, bot_parse

PAGE = 5
BUTTONS_MAX = 48
ORDER = ("season", "width", "profile", "diameter")
SEASONS = {"winter": "Зима", "summer": "Лето", "all": "Всесезонные", "unknown": "Прочие"}     # «unknown»: the supplier did not say
SEASON_ADJ = {"winter": "зимние", "summer": "летние", "all": "всесезонные", "unknown": ""}
SORTS = (("cheap", "дешевле"), ("dear", "дороже"), ("pop", "популярные"))
SORT_WORDS = dict(SORTS)
M_CAT, M_SEARCH, M_ORDERS, M_CONTACT, M_PARTNER = "Каталог", "Поиск", "Мои заказы", "Связаться", "Партнёрам"
MENU_CODES = {"cat": M_CAT, "search": M_SEARCH, "orders": M_ORDERS, "contact": M_CONTACT, "partner": M_PARTNER}
STOP = {"шины", "шина", "шин", "резина", "резину", "нужна", "нужны", "нужен", "нужно", "есть", "на", "для", "мне", "и", "или", "в", "по",
        "наличии", "размер", "размера", "радиус", "колеса", "колёса", "купить", "цена", "цены", "сколько", "стоит", "хочу", "подберите",
        "подобрать", "комплект", "штуки", "шт", "есть?", "какие", "какая", "что", "у", "вас", "покажи", "покажите", "найди", "найти",
        "tyres", "tires", "tyre", "tire", "r", "zr"}
_TR = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "i", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "h", "c",
                "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))
_WORD = re.compile(r"[a-zа-яё0-9]+", re.IGNORECASE)


# ---- the settings and the menu --------------------------------------------------------------------------------------------------------

def on(conn) -> bool:
    from . import bot_setup
    return bot_setup.on(conn, "catalog")


def menu_rows(d: dict) -> List[List[tuple]]:
    """The buttons under the chat: [(label, code)] rows; «Партнёрам» only for who came by /start partner."""
    rows = [[(M_CAT, "cat"), (M_SEARCH, "search")], [(M_ORDERS, "orders"), (M_CONTACT, "contact")]]
    if (d.get("state") or {}).get("pmark"):
        rows.append([(M_PARTNER, "partner")])
    return rows


def menu_word(text: str) -> str:
    plain = "".join(ch for ch in text.lower() if ch.isalpha() or ch == " ").strip()
    for code, label in MENU_CODES.items():
        if plain == label.lower():
            return code
    return "cat" if plain == bot.MENU_PICK.lower() else ""


def _money(value) -> str:
    return "{:,}".format(int(value)).replace(",", " ")


def _st(d: dict) -> dict:
    st = d["state"].get("cat")
    if not isinstance(st, dict):
        st = d["state"]["cat"] = {}
    st.setdefault("q", {})
    st.setdefault("f", {})
    return st


def _tires(items) -> List[dict]:
    return [t for t, _i in items.values()]


def _size_text(q: dict) -> str:
    if q.get("width") and q.get("profile") and q.get("diameter"):
        return "%s/%s R%s" % (q["width"], q["profile"], q["diameter"])
    parts = [str(q[k]) for k in ("width", "profile") if q.get(k)]
    out = "/".join(parts)
    if q.get("diameter"):
        out = (out + " " if out else "") + "R%s" % q["diameter"]
    return out


def _size_data(q: dict) -> str:
    return "c:z:%s-%s-%s" % (q["width"], q["profile"], q["diameter"])


# ---- the help: no dead end ------------------------------------------------------------------------------------------------------------

def help_rows(conn) -> List[List[tuple]]:
    from . import bot_setup
    rows = []
    if bot_setup.on(conn, "ask"):
        rows.append([("✍️ Оставить заявку", "c:lead")])
    rows.append([("📞 Позвоните мне", "call")])
    link = bot_setup.site_link(conn)
    if link:
        rows.append([("Заявка на сайте", link)])
    return rows


def help_text(conn) -> str:
    from . import bot_setup
    phone = bot_setup.shop_phone(conn)
    return bot_setup.text(conn, "cat_help") + (("\nТелефон: " + phone) if phone else "")


def contact(conn, d: dict) -> List[bot.Out]:
    """«Связаться» of the menu: the text of before (the next text to the manager when «ask» is on) and the ways to reach a person."""
    from . import bot_setup
    if bot_setup.on(conn, "ask"):                          # as «Связаться» of before: the next text goes to the manager
        d["state"]["ask"] = 1
    return [{"text": bot.contact_text(conn) + "\n\n" + help_text(conn), "buttons": help_rows(conn)}]


def not_understood(conn, d: dict) -> List[bot.Out]:
    from . import bot_setup
    return [{"text": bot_setup.text(conn, "cat_unclear") + "\n\n" + help_text(conn),
             "buttons": [[("Каталог", "c:new")]] + help_rows(conn)}]


def lead(conn, d: dict) -> List[bot.Out]:
    """«Оставить заявку»: the next text goes to the manager (bot_ask through bot._text, as after «Связаться»)."""
    from . import bot_setup
    if not bot_setup.on(conn, "ask"):
        return contact(conn, d)
    d["state"]["ask"] = 1
    return [{"text": bot_setup.text(conn, "cat_lead"), "buttons": [[("Каталог", "c:new")]]}]


# ---- the matching ---------------------------------------------------------------------------------------------------------------------

def _latin(word: str) -> str:
    return "".join(_TR.get(ch, ch) for ch in word.lower())


def _model_words(tire: dict) -> set:
    return {_latin(w) for w in _WORD.findall(str(tire.get("model") or ""))}


def _fits(tire: dict, q: dict, f: Optional[dict] = None, keys=None) -> bool:
    f = f or {}
    for key in keys or ("width", "profile", "diameter"):
        if key == "season":
            if q.get("season") and tire["season"] != q["season"]:
                return False
        elif q.get(key) and int(tire[key]) != int(q[key]):
            return False
    if keys is None:
        if q.get("season") and tire["season"] != q["season"]:
            return False
        studs = f.get("studs") or q.get("studs")
        if studs in ("1", "0") and (tire["season"] != "winter" or bool(tire["studded"]) != (studs == "1")):
            return False
        brand = f.get("brand") or q.get("brand")
        if brand and str(tire.get("brand") or "").lower() != brand.lower():
            return False
        if q.get("words"):
            have = _model_words(tire)
            if not all(have & set(group) for group in q["words"]):
                return False
        if f.get("maxp") and int(tire["offer"]["price"]) > int(f["maxp"]):
            return False
        point = f.get("point")
        if point and not _at_point(tire, point):
            return False
    return True


def _at_point(tire: dict, point) -> bool:
    for s in tire["offer"].get("stock") or []:
        if s.get("kind") == "point" and int(s.get("qty") or 0) > 0 and (point == "any" or str(s.get("pointId")) == str(point)):
            return True
    return False


def _popular(conn) -> Dict[str, int]:
    """goods_id → the pieces ordered with us (every order of the panel): «популярные» of the list."""
    try:
        return {str(g): int(n or 0) for g, n in conn.execute("SELECT goods_id, SUM(qty) FROM order_item GROUP BY goods_id")}
    except Exception:                                       # noqa: BLE001 — an order never breaks on this
        return {}


def _sorted(conn, pool: List[dict], how: str) -> List[dict]:
    if how == "dear":
        return sorted(pool, key=lambda t: (-int(t["offer"]["price"]), t["title"], t["id"]))
    if how == "pop":
        pop = _popular(conn)
        return sorted(pool, key=lambda t: (-pop.get(str(t["id"]), 0), int(t["offer"]["price"]), t["title"], t["id"]))
    return sorted(pool, key=lambda t: (int(t["offer"]["price"]), t["title"], t["id"]))


# ---- the steps: season → width → profile → radius -------------------------------------------------------------------------------------

def start(conn, d: dict, items, edit: bool = False) -> List[bot.Out]:
    """«Каталог»: a new choice from the season."""
    st = _st(d)
    st.update(q={}, f={}, off=0, view="q")
    st.pop("ids", None)
    return step(conn, d, items, edit)


def _counts(items, q: dict, key: str) -> Counter:
    keys = [k for k in ORDER if k != key and q.get(k)]
    return Counter(t[key] if key == "season" else int(t[key]) for t in _tires(items) if _fits(t, q, keys=keys or ("width",)))


def step(conn, d: dict, items, edit: bool = False) -> List[bot.Out]:
    """The next question with the number of tyres on each button (a single choice is taken by itself), else the list."""
    from . import bot_cars, bot_setup
    st = _st(d)
    q = st["q"]
    auto = q.setdefault("_auto", [])
    if not items:
        return [dict({"text": "Каталог сейчас обновляется, попробуйте чуть позже.\n\n" + help_text(conn), "buttons": help_rows(conn)},
                     edit=edit)]
    for key in ORDER:
        if q.get(key):
            continue
        counts = _counts(items, q, key)
        if not counts:
            st["q"] = {}
            return [dict({"text": bot_setup.text(conn, "cat_none") + "\n\n" + help_text(conn),
                          "buttons": [[("Каталог", "c:new")]] + help_rows(conn)}, edit=edit)]
        if len(counts) == 1:
            q[key] = next(iter(counts))
            auto.append(key)
            continue
        chosen = " ".join(p for p in (SEASON_ADJ.get(q.get("season"), ""), _size_text(q)) if p)
        head = ("Выбрано: %s.\n" % chosen) if chosen else ""
        rows: List[List[tuple]] = []
        if key == "season":
            text = head + bot_setup.text(conn, "cat_season")
            rows.append([("%s · %d" % (SEASONS[s], counts[s]), "c:s:" + s) for s in SEASONS if counts.get(s)])
            if not any(q.get(k) for k in ("width", "profile", "diameter")):
                quick = []
                for size in bot_setup.popular_sizes(conn):
                    got = bot_parse.size(size)
                    n = sum(1 for t in _tires(items) if _fits(t, got, keys=("width", "profile", "diameter")))
                    if n:
                        quick.append(("%s · %d" % (_size_text(got), n), _size_data(got)))
                rows += [quick[i:i + 2] for i in range(0, len(quick), 2)]
                last = d["state"].get("last_size")
                if isinstance(last, dict) and last.get("width"):
                    rows.append([("Мой прошлый размер: %s" % _size_text(last), _size_data(last))])
                if bot_setup.on(conn, "cars") and bot_cars.active(conn):
                    rows.append([("🚗 Подбор по машине", "c:car")])
        else:
            text = head + {"width": "Выберите ширину шины.", "profile": "Выберите профиль (высоту).",
                           "diameter": "Выберите радиус (диаметр диска)."}[key] + " На кнопке — сколько вариантов в наличии."
            code = {"width": "w", "profile": "p", "diameter": "d"}[key]
            values = sorted(counts)
            label = "R%d · %d" if key == "diameter" else "%d · %d"
            buttons = [(label % (v, counts[v]), "c:%s:%d" % (code, v)) for v in values[:BUTTONS_MAX]]
            rows += [buttons[i:i + 4] for i in range(0, len(buttons), 4)]
            if len(values) > BUTTONS_MAX:
                text += " Или напишите размер."
        nav = [("« Назад", "c:up")] if any(q.get(k) and k not in auto for k in ORDER) else []
        rows.append(nav + [("Связаться", "c:help")])
        return [{"text": text, "buttons": rows, "edit": edit}]
    st["view"], st["off"] = "q", 0
    return show(conn, d, items, edit)


def up(conn, d: dict, items) -> List[bot.Out]:
    """«« Назад» of the steps: the last choice made by the buyer (and what was taken by itself after it) goes."""
    q = _st(d)["q"]
    auto = q.setdefault("_auto", [])
    chosen = [k for k in ORDER if q.get(k)]
    while chosen and chosen[-1] in auto:
        key = chosen.pop()
        q.pop(key, None)
        auto.remove(key)
    if chosen:
        q.pop(chosen.pop(), None)
    for key in list(auto):                                  # what was taken by itself is asked again with the new choice
        if key not in chosen:
            auto.remove(key)
            q.pop(key, None)
    return step(conn, d, items, edit=True)


# ---- the list, the card ---------------------------------------------------------------------------------------------------------------

def _pool(conn, d: dict, items) -> List[dict]:
    st = _st(d)
    if st.get("view") == "ids":
        found = [items[g][0] for g in st.get("ids") or [] if g in items]
        return found
    return _sorted(conn, [t for t in _tires(items) if _fits(t, st["q"], st["f"])], st.get("sort") or "cheap")


def _line(n: int, t: dict) -> str:
    season = SEASON_ADJ.get(t["season"], "")
    if t["season"] == "winter":
        season += ", шипы" if t["studded"] else ", без шипов"
    return "%d. %s — %s ₽ · %s · в наличии: %s" % (n, t["title"], _money(t["offer"]["price"]), season, bot.stock_words(int(t["offer"]["totalQty"])))


def _filters_line(conn, st: dict) -> str:
    f = st["f"]
    parts = []
    if f.get("brand"):
        parts.append(f["brand"])
    if f.get("studs") in ("1", "0"):
        parts.append("шипы" if f["studs"] == "1" else "без шипов (липучка)")
    if f.get("maxp"):
        parts.append("до %s ₽" % _money(f["maxp"]))
    if f.get("point"):
        parts.append("на точке" if f["point"] == "any" else "на точке «%s»" % _point_name(conn, f["point"]))
    return ", ".join(parts)


def _point_name(conn, pid) -> str:
    from . import bot_order
    for p in bot_order.points(conn):
        if str(p["id"]) == str(pid):
            return p["name"]
    return "—"


def _q_words(q: dict) -> str:
    words = [SEASON_ADJ.get(q.get("season"), "")]
    if q.get("studs") in ("1", "0"):
        words.append("шипы" if q["studs"] == "1" else "без шипов")
    words += [q.get("brand") or "", " ".join(sorted(g[0] for g in q.get("words") or [])), _size_text(q)]
    return " ".join(w for w in words if w)


def show(conn, d: dict, items, edit: bool = True, lead_text: str = "") -> List[bot.Out]:
    """The list: 5 at a time with «Ещё 5», the order, the filters, «Изменить размер»; a button opens the card."""
    from . import bot_setup
    st = _st(d)
    pool = _pool(conn, d, items)
    q = st["q"]
    if q.get("width") and q.get("profile") and q.get("diameter") and st.get("view") != "ids":
        d["state"]["last_size"] = {"width": int(q["width"]), "profile": int(q["profile"]), "diameter": int(q["diameter"])}
    if not pool:
        if st["f"]:
            return [{"text": "С этими фильтрами ничего нет (%s)." % _filters_line(conn, st),
                     "buttons": [[("Сбросить фильтры", "c:fx"), ("Фильтры", "c:f")], [("Изменить размер", "c:new")]] + help_rows(conn),
                     "edit": edit}]
        return [{"text": bot_setup.text(conn, "cat_none") + "\n\n" + help_text(conn), "buttons": [[("Каталог", "c:new")]] + help_rows(conn),
                 "edit": edit}]
    start_ = max(int(st.get("off") or 0), 0)
    if start_ >= len(pool):
        start_ = 0
    st["off"] = start_
    shown = pool[start_:start_ + PAGE]
    if st.get("view") == "ids":
        head = st.get("title") or "Варианты"
    else:
        words = _q_words(q) or "шины"
        head = "%s — найдено %d. Сортировка: %s." % (words[:1].upper() + words[1:], len(pool), SORT_WORDS[st.get("sort") or "cheap"])
        fl = _filters_line(conn, st)
        if fl:
            head += " Фильтры: %s." % fl
    lines = [_line(start_ + i + 1, t) for i, t in enumerate(shown)]
    text = ((lead_text + "\n\n") if lead_text else "") + head + "\n\n" + "\n".join(lines) + "\n\nНажмите на шину — покажу фото и цену за комплект."
    rows = [[("%d. %s %s — %s ₽" % (start_ + i + 1, t.get("brand") or "", t.get("model") or "", _money(t["offer"]["price"])), "c:o:" + t["id"])]
            for i, t in enumerate(shown) if len("c:o:" + t["id"]) <= 64]
    nav = []
    if start_ > 0:
        nav.append(("« Назад", "c:pv"))
    rest = len(pool) - start_ - len(shown)
    if rest > 0:
        nav.append(("Ещё %d »" % min(PAGE, rest), "c:nx"))
    if nav:
        rows.append(nav)
    if st.get("view") == "ids":
        rows.append([("« Назад к списку", "c:lq") if st.get("back") else ("Каталог", "c:new")])
    else:
        rows.append([("Сортировка: %s" % SORT_WORDS[st.get("sort") or "cheap"], "c:so"), ("Фильтры", "c:f")])
        rows.append([("Изменить размер", "c:new"), ("Связаться", "c:help")])
    return [{"text": text[:3900], "buttons": rows, "edit": edit}]


def card(conn, d: dict, items, goods_id: str) -> List[bot.Out]:
    """The card: the photo, the price of one and of four, the stock in words, the season and the studs; the order, «Похожие», back."""
    from . import bot_setup
    found = items.get(goods_id)
    if found is None:
        return [{"text": "Этих шин уже нет в наличии.", "buttons": [[("« Назад к списку", "c:l"), ("Каталог", "c:new")]], "edit": True}]
    t = found[0]
    price, total = int(t["offer"]["price"]), int(t["offer"]["totalQty"])
    qty = min(bot.SET, total)
    season = bot.SEASON_WORDS.get(t["season"], "")
    if t["season"] == "winter":
        season += ", шипы" if t["studded"] else ", без шипов (липучка)"
    sums = "%s ₽ за 1 шт · %s ₽ за %d шт" % (_money(price), _money(price * qty), qty)
    if bot_setup.on(conn, "ahead") and qty == bot.SET:
        fit = bot_setup.mount_prices(conn).get(int(t.get("diameter") or 0))
        if fit:
            sums += ", с монтажом %s ₽" % _money(price * qty + fit)
    text = "\n".join(p for p in (t["title"], season, sums, "В наличии: " + bot.stock_words(total)) if p)
    rows = [[("%d шт — в заказ" % qty, "c:b:" + t["id"])], [("Другое кол-во", "c:bo:" + t["id"]), ("Похожие", "c:sim:" + t["id"])],
            [("« Назад к списку", "c:l")]]
    return [{"text": text, "photo": (t.get("images") or [""])[0], "buttons": rows, "edit": True}]


def similar(conn, d: dict, items, goods_id: str) -> List[bot.Out]:
    """«Похожие»: the same size and season, other tyres, the nearest price first."""
    st = _st(d)
    found = items.get(goods_id)
    if found is None:
        return card(conn, d, items, goods_id)
    t = found[0]
    q = {"width": t["width"], "profile": t["profile"], "diameter": t["diameter"], "season": t["season"]}
    pool = [x for x in _tires(items) if x["id"] != t["id"] and _fits(x, q)]
    pool.sort(key=lambda x: (abs(int(x["offer"]["price"]) - int(t["offer"]["price"])), x["title"], x["id"]))
    if not pool:
        return [{"text": "Других шин этого размера и сезона сейчас нет.\n\n" + help_text(conn),
                 "buttons": [[("« Назад к шине", "c:o:" + t["id"])]] + help_rows(conn), "edit": True}]
    st["back"] = st.get("view") != "ids" or bool(st.get("back"))
    st.update(view="ids", ids=[x["id"] for x in pool[:30]], title="Похожие на %s (тот же размер и сезон):" % t["title"], off=0)
    return show(conn, d, items)


# ---- the filters ----------------------------------------------------------------------------------------------------------------------

def _without(st: dict, name: str) -> dict:
    return {k: v for k, v in st["f"].items() if k != name}


def filters(conn, d: dict, items) -> List[bot.Out]:
    st = _st(d)
    st["view"] = "q"
    f = st["f"]
    pool = [t for t in _tires(items) if _fits(t, st["q"], f)]
    rows = [[("Бренд: %s" % (f.get("brand") or "все"), "c:fb")]]
    if any(t["season"] == "winter" for t in _tires(items) if _fits(t, st["q"], _without(st, "studs"))):
        rows.append([("Шипы: %s" % {"1": "шипованные", "0": "без шипов (липучка)"}.get(f.get("studs"), "не важно"), "c:fs")])
    rows.append([("Цена: %s" % (("до %s ₽" % _money(f["maxp"])) if f.get("maxp") else "любая"), "c:fp")])
    if any(_at_point(t, "any") for t in _tires(items) if _fits(t, st["q"], _without(st, "point"))):
        rows.append([("Наличие: %s" % (("на точке «%s»" % _point_name(conn, f["point"])) if f.get("point") not in (None, "", "any")
                                       else "на любой точке" if f.get("point") == "any" else "любое"), "c:fn")])
    rows.append([("Показать (%d)" % len(pool), "c:l"), ("Сбросить", "c:fx")])
    return [{"text": "Фильтры. Нажмите, чтобы изменить. Найдено: %d." % len(pool), "buttons": rows, "edit": True}]


def _brands(items, st) -> List[tuple]:
    counts = Counter(str(t.get("brand") or "") for t in _tires(items) if _fits(t, st["q"], _without(st, "brand")))
    return sorted(((b, n) for b, n in counts.items() if b), key=lambda bn: bn[0].lower())


def brand_pick(conn, d: dict, items, value: str) -> List[bot.Out]:
    st = _st(d)
    brands = _brands(items, st)
    shown = st.get("brands") or []
    if value == "all":
        st["f"].pop("brand", None)
    elif value.isdigit() and int(value) < len(shown) and shown[int(value)] in {b for b, _n in brands}:
        st["f"]["brand"] = shown[int(value)]                # by the name shown: a list changed meanwhile never picks another brand
    else:
        st["brands"] = [b for b, _n in brands[:BUTTONS_MAX]]
        rows = [[("Все бренды", "c:fb:all")]]
        buttons = [("%s · %d" % (b, n), "c:fb:%d" % i) for i, (b, n) in enumerate(brands[:BUTTONS_MAX])]
        rows += [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [[("« Фильтры", "c:f")]]
        return [{"text": "Выберите бренд. На кнопке — сколько вариантов.", "buttons": rows, "edit": True}]
    st["off"] = 0
    return filters(conn, d, items)


def price_steps(prices: List[int]) -> List[int]:
    """«до …» of the filter: the quarters of the prices of the list, rounded up to 500 ₽ (never a sum not seen in the list)."""
    prices = sorted(int(p) for p in prices)
    if len(prices) < 2:
        return []
    out = []
    for share in (0.25, 0.5, 0.75):
        value = prices[min(int(len(prices) * share), len(prices) - 1)]
        step_ = -(-value // 500) * 500
        if step_ not in out and step_ < prices[-1]:
            out.append(step_)
    return out


def price_pick(conn, d: dict, items, value: str) -> List[bot.Out]:
    st = _st(d)
    if value.isdigit():
        if int(value):
            st["f"]["maxp"] = int(value)
        else:
            st["f"].pop("maxp", None)
        st["off"] = 0
        return filters(conn, d, items)
    pool = [t for t in _tires(items) if _fits(t, st["q"], _without(st, "maxp"))]
    steps = price_steps([t["offer"]["price"] for t in pool])
    buttons = [("до %s ₽ · %d" % (_money(s), sum(1 for t in pool if int(t["offer"]["price"]) <= s)), "c:fp:%d" % s) for s in steps]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [[("Любая цена", "c:fp:0")], [("« Фильтры", "c:f")]]
    return [{"text": "Цена за 1 шт — до скольки?", "buttons": rows, "edit": True}]


def point_pick(conn, d: dict, items, value: str) -> List[bot.Out]:
    from . import bot_order
    st = _st(d)
    if value:
        if value == "0":
            st["f"].pop("point", None)
        else:
            st["f"]["point"] = value
        st["off"] = 0
        return filters(conn, d, items)
    pool = [t for t in _tires(items) if _fits(t, st["q"], _without(st, "point"))]
    rows = [[("На любой точке · %d" % sum(1 for t in pool if _at_point(t, "any")), "c:fn:any")]]
    for p in bot_order.points(conn):
        n = sum(1 for t in pool if _at_point(t, p["id"]))
        if n:
            rows.append([("%s · %d" % (p["name"], n), "c:fn:%s" % p["id"])])
    rows += [[("Не важно", "c:fn:0")], [("« Фильтры", "c:f")]]
    return [{"text": "Только то, что уже лежит на точке (можно забрать без ожидания склада)?", "buttons": rows, "edit": True}]


# ---- the cars -------------------------------------------------------------------------------------------------------------------------

def cars(conn, d: dict, items, code: str, value: str) -> List[bot.Out]:
    """«Подбор по машине»: the make → the model → its sizes with the number in stock → the steps of that size."""
    from . import bot_cars
    rows_ = bot_cars.active(conn)
    makes = sorted({r["brand"] for r in rows_}, key=str.lower)
    if not rows_:
        return start(conn, d, items, edit=True)
    st = _st(d)
    shown_makes, shown_cars = st.get("makes") or [], st.get("cars") or []
    if code == "cb" and value.isdigit() and int(value) < len(shown_makes) and shown_makes[int(value)] in makes:
        make = shown_makes[int(value)]
        picked = [r for r in rows_ if r["brand"] == make][:96]
        st["cars"] = [r["slug"] for r in picked]
        buttons = [("%s%s" % (r["model"], (" (%s)" % r["years"]) if r["years"] else ""), "c:cm:%d" % i) for i, r in enumerate(picked)]
        rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [[("« Марки", "c:car")]]
        return [{"text": "%s: выберите модель." % make, "buttons": rows, "edit": True}]
    by_slug = {r["slug"]: r for r in rows_}
    if code == "cm" and value.isdigit() and int(value) < len(shown_cars) and shown_cars[int(value)] in by_slug:
        car = by_slug[shown_cars[int(value)]]
        return _car_sizes(conn, d, items, car, makes)
    if code in ("car", "cb", "cm"):                       # the list changed (or «Подбор по машине»): the makes again
        st["makes"] = makes[:96]
        buttons = [(m, "c:cb:%d" % i) for i, m in enumerate(makes[:96])]
        rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)] + [[("« Каталог", "c:new")]]
        return [{"text": "Выберите марку машины." if code == "car" else "Список машин изменился. Выберите марку заново.", "buttons": rows,
                 "edit": True}]
    return start(conn, d, items, edit=True)


def _car_sizes(conn, d: dict, items, car: dict, makes: List[str]) -> List[bot.Out]:
    """The factory sizes of the car with the number of tyres in stock; «« Модели» back."""
    buttons = []
    for size in car["sizes"]:
        got = bot_parse.size(size)
        n = sum(1 for t in _tires(items) if _fits(t, got, keys=("width", "profile", "diameter")))
        if n:
            buttons.append(("%s · %d" % (_size_text(got), n), _size_data(got)))
    name = "%s %s%s" % (car["brand"], car["model"], (" (%s)" % car["years"]) if car["years"] else "")
    shown = _st(d).get("makes") or []
    back = [("« Модели", "c:cb:%d" % shown.index(car["brand"]))] if car["brand"] in shown else [("« Марки", "c:car")]
    if not buttons:
        return [{"text": "%s: заводские размеры %s. Сейчас таких шин нет в наличии.\n\n%s" % (name, ", ".join(car["sizes"]) or "—", help_text(conn)),
                 "buttons": [back] + help_rows(conn), "edit": True}]
    return [{"text": "%s — заводские размеры. На кнопке — сколько вариантов в наличии." % name,
             "buttons": [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [back], "edit": True}]


# ---- the buttons ----------------------------------------------------------------------------------------------------------------------

def button(conn, d: dict, value: str, items, now: str) -> List[bot.Out]:
    """A button «c:…» of the catalog."""
    from . import bot_order
    st = _st(d)
    code, _sep, arg = value.partition(":")
    q = st["q"]
    if code == "new":
        return start(conn, d, items, edit=True)
    if code in ("s", "w", "p", "d") and arg:
        key = {"s": "season", "w": "width", "p": "profile", "d": "diameter"}[code]
        if key == "season":
            if arg not in SEASONS:
                return start(conn, d, items, edit=True)
            q[key] = arg
        elif arg.isdigit():
            q[key] = int(arg)
        return step(conn, d, items, edit=True)
    if code == "z":
        got = bot_parse.size(arg.replace("-", " "))
        if not (got.get("width") and got.get("profile") and got.get("diameter")):
            return start(conn, d, items, edit=True)
        st.update(q=dict(got, _auto=[]), f={}, off=0, view="q")
        return step(conn, d, items, edit=True)
    if code == "up":
        return up(conn, d, items)
    if code == "help":
        return [dict(contact(conn, d)[0], edit=True)]
    if code == "lead":
        return lead(conn, d)
    if code in ("nx", "pv"):
        st["off"] = max(int(st.get("off") or 0) + (PAGE if code == "nx" else -PAGE), 0)
        return show(conn, d, items)
    if code == "so":
        names = [s for s, _w in SORTS]
        st["sort"] = names[(names.index(st.get("sort") or "cheap") + 1) % len(names)]
        st["off"] = 0
        return show(conn, d, items)
    if code == "l":
        return show(conn, d, items)
    if code == "lq":
        st.update(view="q", off=0, back=False)
        st.pop("ids", None)
        return show(conn, d, items)
    if code == "o" and arg:
        return card(conn, d, items, arg)
    if code == "sim" and arg:
        return similar(conn, d, items, arg)
    if code in ("b", "bo") and arg:
        outs = bot_order.start(conn, d, arg, items, now)
        if (d["state"].get("co") or {}).get("step") == "qty":
            found = items.get(arg)
            qty = min(bot.SET, int(found[0]["offer"]["totalQty"])) if found else bot.SET
            return bot_order.quantity(conn, d, "other" if code == "bo" else str(qty), items, now)
        return outs
    if code == "f":
        return filters(conn, d, items)
    if code == "fx":
        st["f"], st["off"] = {}, 0
        return show(conn, d, items)
    if code == "fb":
        return brand_pick(conn, d, items, arg)
    if code == "fs":
        cycle = {None: "1", "1": "0", "0": None}
        new = cycle.get(st["f"].get("studs"))
        if new:
            st["f"]["studs"] = new
        else:
            st["f"].pop("studs", None)
        st["off"] = 0
        return filters(conn, d, items)
    if code == "fp":
        return price_pick(conn, d, items, arg)
    if code == "fn":
        return point_pick(conn, d, items, arg)
    if code in ("car", "cb", "cm"):
        return cars(conn, d, items, code, arg)
    return [{"text": "Эта кнопка устарела.", "buttons": [[("Каталог", "c:new")]], "edit": True}]


# ---- the search in plain words --------------------------------------------------------------------------------------------------------

def _tokens(text: str) -> List[str]:
    out = []
    for word in _WORD.findall(text.lower()):
        if word in STOP or word.isdigit() or not any(ch.isalpha() for ch in word):
            continue
        if bot_parse.season(word) is not None or bot_parse.studs(word) is not None:
            continue
        if re.fullmatch(r"[rр]\d{2}|\d{2,3}[a-zа-я]{1,2}", word):        # «r16», «94t» — the size, not a word
            continue
        out.append(word)
    return out


def find_brand(token: str, brands: List[str]) -> str:
    """The brand of the catalog a word names, a typo forgiven (difflib), the Cyrillic read as Latin; '' — none."""
    lat = _latin(token)
    if len(lat) < 3:
        return ""
    names = {}
    for b in brands:
        full = _latin(b)
        names.setdefault(full, b)
        names.setdefault(full.split()[0] if full.split() else full, b)
    if lat in names:
        return names[lat]
    if len(lat) < 4:
        return ""
    got = difflib.get_close_matches(lat, list(names), n=1, cutoff=0.75)
    return names[got[0]] if got else ""


def _model_group(token: str, vocab: set) -> List[str]:
    lat = _latin(token)
    if lat in vocab:
        return [lat]
    group = sorted(w for w in vocab if len(lat) >= 3 and w.startswith(lat))[:20]
    if not group and len(lat) >= 4:
        group = difflib.get_close_matches(lat, list(vocab), n=3, cutoff=0.8)
    return list(group)


def read(text: str, items) -> dict:
    """{"width", "profile", "diameter", "season", "studs", "brand", "words"} of a free text (only what is found)."""
    got = bot_parse.parse(text)
    q: dict = dict(got["size"])
    if got["season"]:
        q["season"] = got["season"]
    if got["studs"] is not None:
        q["studs"] = "1" if got["studs"] else "0"
    tires = _tires(items)
    brands = sorted({str(t.get("brand") or "") for t in tires if t.get("brand")})
    vocab = set()
    for t in tires:
        vocab |= _model_words(t)
    words = []
    for token in _tokens(text):
        if not q.get("brand"):
            brand = find_brand(token, brands)
            if brand:
                q["brand"] = brand
                continue
        if brands and _latin(token) in {_latin(w) for b in brands for w in b.split()}:
            continue                                        # the second word of a brand
        group = _model_group(token, vocab)
        if group and len(words) < 5:
            words.append(group)
    if words:
        q["words"] = words
    return q


def search(conn, d: dict, text: str, items) -> Optional[List[bot.Out]]:
    """The free text: the list of what fits, or «нет» with the near variants; None — nothing in it was understood."""
    from . import bot_setup
    q = read(text, items)
    if not q:
        return None
    st = _st(d)
    base = {k: v for k, v in q.items() if k not in ("brand", "studs")}
    st.update(q=dict(base, _auto=[]), f={k: q[k] for k in ("brand", "studs") if q.get(k)}, off=0, view="q",
              sort=st.get("sort") or "cheap", back=False)
    st.pop("ids", None)
    if any(_fits(t, q) for t in _tires(items)):
        return show(conn, d, items, edit=False)
    st["f"] = {}
    lead_text = bot_setup.text(conn, "cat_none")
    relaxed, what = dict(q), []
    for key, word in (("words", "модели"), ("studs", "шипов"), ("season", "сезона"), ("brand", "бренда")):
        if relaxed.pop(key, None) is None:
            continue
        what.append(word)
        pool = _sorted(conn, [t for t in _tires(items) if _fits(t, relaxed)], "cheap")
        if pool and (relaxed.get("width") or relaxed.get("diameter") or relaxed.get("brand")):
            st.update(view="ids", ids=[t["id"] for t in pool[:30]], title="Близкие варианты (без учёта %s): %s" % (", ".join(what),
                                                                                                                    _q_words(relaxed) or "шины"))
            return _with_help(conn, show(conn, d, items, edit=False, lead_text=lead_text))
    if q.get("width") and q.get("profile") and q.get("diameter"):
        near = [t for t in _tires(items) if int(t["diameter"]) == int(q["diameter"]) and abs(int(t["width"]) - int(q["width"])) <= 20
                and abs(int(t["profile"]) - int(q["profile"])) <= 10 and (not q.get("season") or t["season"] == q["season"])]
        near.sort(key=lambda t: (abs(int(t["width"]) - int(q["width"])) / 10 + abs(int(t["profile"]) - int(q["profile"])) / 5,
                                 int(t["offer"]["price"]), t["id"]))
        if near:
            st.update(view="ids", ids=[t["id"] for t in near[:30]],
                      title="Близкие размеры — это другой размер, подходит ли он вашей машине, подскажет менеджер:")
            return _with_help(conn, show(conn, d, items, edit=False, lead_text=lead_text))
    return [{"text": lead_text + "\n\n" + help_text(conn), "buttons": [[("Каталог", "c:new")]] + help_rows(conn)}]


def _with_help(conn, outs: List[bot.Out]) -> List[bot.Out]:
    outs[-1]["buttons"] = (outs[-1].get("buttons") or []) + help_rows(conn)
    outs[-1]["text"] += "\n\n" + help_text(conn)
    return outs
