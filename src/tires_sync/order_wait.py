"""What a waiting client wants (stage «Ожидает наличие») and the check of waiting cards against the stock.
A line is one wanted tire (size, season, studs, quantity, optional brand, model, code) with two ticks: other brands, other sizes.
A card is found exactly when every line is in stock under its own terms; it is found with analogs when every line is covered but some
only by an analog (another brand and/or a neighbour size). A partial find marks nothing: a part of the set is no sale (owner, 2026-10-15).
Found exactly, the client is written to by itself in the order's Avito chat, in the working hours, once per stay in the stage (the owner
2026-11-04, `_tell_client`); when it cannot go the responsible manager gets the task instead. Found with analogs: «появился аналог» the
same way (2026-11-27). Both go by themselves only with the owner's switch «Автоотправка предложений из листа ожидания» (auto_on, off by
default): off, the manager's task has the words and the button. No Avito chat: the task to call the client. The bare answers «Да» / «Нет»
are read (replies)."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from . import message_texts, order_templates as templates, orders, store
from .suppliers import supplier_of_id
from .webmim import brand_key, studs_named

SEASONS = ("", "winter", "summer", "all")
SEASON_NAMES = {"winter": "зима", "summer": "лето", "all": "всесезон"}
STUDS = ("", "yes", "no")
STUD_NAMES = {"yes": "шипы", "no": "без шипов"}
NEIGHBOUR_WIDTH, NEIGHBOUR_PROFILE = 10, 5          # «другие размеры»: the same rim, the width within ±10 mm, the profile within ±5
TAG_EXACT, TAG_ANALOG = "Появилось", "Есть аналоги"
TASK_EXACT, TASK_ANALOG = 0, -1                      # the «rule» numbers of the two system tasks (a task is one per card per stay in the stage)
TASK_REPLY = -5                                      # «Клиент ответил…» (order_engine: −2 placed, −3 arrived; order_intercity: −4 shipped)
TITLE_REPLY = "Клиент ответил на сообщение о наличии"
TASK_SILENT = -6                                     # «Клиент молчит…»: no answer to «появилось в наличии» (the owner 2026-11-05)
TITLE_SILENT = "Клиент молчит 3 дня: снять с него шины?"
SILENT_DAYS = 3                                      # calendar days from the send
MAX_SENDS = 20                                       # messages per cycle: the rest go at the next one, an hour later
NAME_WORDS = re.compile(r"\d{3}[/ ]?\d{2}([/ ]?Z?R?\d{2}C?)?|Z?R\d{2}C?|\d{2,3}(/\d{2,3})?[H-Z]|XL|RF|RFT|RUNFLAT|-|"
                        r"ШИН[АЫ]?|РЕЗИНА|НОВ\w*|ЗИМН\w*|ЗИМА|ЛЕТН\w*|ЛЕТО|ВСЕСЕЗОН\w*|ШИП\w*|НЕШИП\w*|БЕЗ|ЛИПУЧКА")
BEFORE_MODEL = re.compile(r"\d{2,3}|[A-Z]")                 # in WebMIM's own names the indexes stand before the model: «IKON 205/55/16 T 94 Test Model»
HELD = "wait_held:%s"                                # app_state, per send mark: the positions the client was told of, [[position, pieces]]: they are held
SENT_TEXT = "wait_text:%s"                           # app_state, per send mark: the words of a send until it is known to have gone
NOTES = "wait_notes:%s"                              # app_state, per send mark: the journal lines that wait for the send to go (_note)
TAG_OFF = "wait_tag_off:%s"                          # app_state, per send mark: the check took the tag of the find off (_tag_now): it comes back
TITLE_EXACT, TITLE_ANALOG = "Позиция появилась: предложите клиенту", "Есть аналоги: можно предложить клиенту"
TITLE_CHECK = "Позиция появилась: проверьте чат клиента"    # the message may have gone: the same task, without the card's form «отправить клиенту»
TITLE_PRICE = "Позиция появилась: поставьте цену и отправьте клиенту"     # no price: the form has the words with PRICE_GAP (the owner 2026-11-27)
TITLE_CALL, TITLE_CALL_ANALOG = "Позиция появилась: позвоните клиенту", "Есть аналог: позвоните клиенту"     # no Avito chat (the owner 2026-11-27)
FORM_TITLES = (TITLE_EXACT, TITLE_ANALOG, TITLE_PRICE)    # the tasks whose card has the form «Отправить клиенту в чат Авито»
TITLE_YES = "Клиент ответил «Да»: позовите менеджера"
TITLE_NO = "Клиент ответил «Нет»: ожидание закрыто"
TAG_YES = "Клиент ответил: Да"
TOLD_ANALOG = "Предложение аналога отправлено: "      # the record of the journal after the offer of an analog went (not TOLD: it holds no tires)
KIND = "wait_kind:%s"                                # app_state, per send mark: "analog" when the send of the stay offered an analog
AUTO_KEY = "wait_autosend"                           # app_state «1»: «Автоотправка предложений из листа ожидания» on (the owner's switch, off by default)
PRICE_GAP = "[укажите цену]"                         # the price the form of TITLE_PRICE leaves to the manager; a text with it never goes (routes_chats)
AUTO_OFF = ("Автоотправка предложений из листа ожидания выключена (Настройка → Шаблоны сообщений): проверьте текст и нажмите "
            "«Отправить клиенту в чат Авито».")
NO_REASON = "другое: клиент отказался от ожидания (ответил «Нет» на предложение из листа ожидания)"     # «другое»: not «Неблагонадёжный»
FROM_ITEMS = ("Строки «Что нужно клиенту» взяты из позиций заказа (с артикулами): лист ожидания проверяет их сам. Пока менеджер не сохранит "
              "или не поправит строку, клиенту само ничего не уходит — только задача.")
UNCONFIRMED = "wait_from_items:%s"                   # app_state, per order: its lines came from its positions, no person saw them: no send by itself
UNCONFIRMED_NOTE = ("Строки «Что нужно клиенту» взяты из позиций заказа и ещё не подтверждены менеджером: проверьте строки и текст и нажмите "
                    "«Отправить клиенту в чат Авито».")
AUTHOR = "лист ожидания"
TOLD = "Сообщение о наличии отправлено: "             # the record of the journal after the send: the mark of the stay
QUEUED_TOLD = "Сообщение о наличии не отправлено: первым написали заказу №%d"
QUEUED_TASK = "Сообщение о наличии не отправлено: шины первым предлагает менеджер заказу №%d"
QUEUED_OFF = "Сообщение о наличии не отправлено: шины придержаны за заказом №%d"
OFF_EXACT = "Позиция появилась, клиенту не отправлено: сообщение «появилось в наличии» выключено в «Шаблонах сообщений»"   # ТЗ 108: the mark of the stay
OFF_ANALOG = "Аналог появился, клиенту не отправлено: сообщение «предложение аналога» выключено в «Шаблонах сообщений»"
OFF_HELD = "wait_held_off:%s"                        # app_state, per send mark: the tires held while the text is off (ТЗ 108), as HELD
NOT_SENT = "Клиенту само не отправлено: %s"
CUT_OFF = "Сообщение клиенту «появилось в наличии»: неизвестно, ушло ли. Проверьте чат Авито заказа: если сообщения там нет, напишите клиенту, повторно не отправляйте."
PriceOf = Callable[..., object]                      # (offer, chat row) -> the sale price of one tyre as the client would pay it today
COLUMNS = "id, order_id, brand, model, width, profile, radius, season, studded, qty, code, any_brand, any_size"


def _row(row) -> dict:
    line = dict(zip(COLUMNS.split(", "), row))
    line["any_brand"], line["any_size"] = bool(line["any_brand"]), bool(line["any_size"])
    return line


def list_wants(conn, card_id) -> List[dict]:
    return [_row(r) for r in conn.execute("SELECT %s FROM order_want WHERE order_id = ? ORDER BY id" % COLUMNS, (card_id,))]


def lines_from_items(conn, card_id, offers: Iterable, now: str) -> List[dict]:
    """An order in «Ожидает наличие» with positions but no line «Что нужно клиенту» (the wishes in words only, 2026-11-26) was never looked at:
    the check had nothing to compare (the owner's orders of 2026-11-25, the codes «не подтягиваются»). Its positions become its lines, once:
    the position of the unload by its id or code (its size, season, studs and code), else the code and the size of the name. A position with
    no code is left to the manager. Returns the lines of the order."""
    items = conn.execute("SELECT goods_id, code, name, qty FROM order_item WHERE order_id = ? AND qty >= 1 ORDER BY id", (card_id,)).fetchall()
    if not items:
        return []
    offers = list(offers)
    by_id = {str(o.goods_id): o for o in offers}
    by_code = {_norm(o.code): o for o in offers if o.code}
    made = 0
    for goods_id, code, name, qty in items:
        offer = by_id.get(str(goods_id)) or (by_code.get(_norm(code)) if code else None)
        if offer is not None and offer.width and offer.height and offer.diameter:
            line = dict(line_from_offer(offer), code=str(offer.code or code or "").strip(), qty=qty)
        elif not str(code or "").strip():                          # a name alone would fit any tire of its size: the manager's
            continue
        else:
            line = {"code": str(code or "").strip(), "qty": qty}
            size = SIZE_IN_TITLE.search(name or "")
            if size:
                line.update(width=size.group(1), profile=size.group(2), radius=size.group(3))
        try:
            _clean(line)
        except orders.OrderError:
            continue
        add_want(conn, card_id, line, now, AUTHOR, commit=False)
        made += 1
    if made:
        orders.add_event(conn, card_id, now, AUTHOR, "want", FROM_ITEMS)
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '1')", (UNCONFIRMED % card_id,))
    conn.commit()
    return list_wants(conn, card_id)


def _number(value, label: str, low: int, high: int) -> int:
    text = str(value if value is not None else "").strip()
    if not text or text == "0":
        return 0
    if not (text.isascii() and text.isdigit()) or len(text) > 6 or not low <= int(text) <= high:
        raise orders.OrderError("%s: число от %d до %d." % (label, low, high))
    return int(text)


def _flag(value) -> int:
    return 1 if str(value or "").strip().lower() in ("1", "true", "on", "yes", "да") else 0


def _clean(fields: dict) -> dict:
    out = {
        "brand": orders._single(fields.get("brand"), 60, "Бренд"), "model": orders._single(fields.get("model"), 60, "Модель"),
        "code": orders._single(fields.get("code"), 40, "Артикул"),
        "width": _number(fields.get("width"), "Ширина", 100, 400), "profile": _number(fields.get("profile"), "Профиль", 20, 100),
        "radius": _number(fields.get("radius"), "Радиус", 10, 30),
        "any_brand": _flag(fields.get("any_brand")), "any_size": _flag(fields.get("any_size")),
    }
    season = str(fields.get("season") or "").strip()
    if season not in SEASONS:
        raise orders.OrderError("Сезон: зима, лето, всесезон или не указан.")
    studded = str(fields.get("studded") or "").strip()
    if studded not in STUDS:
        raise orders.OrderError("Шипы: да, нет или не указано.")
    out["season"], out["studded"] = season, studded
    qty = str(fields.get("qty") if fields.get("qty") is not None else "1").strip()
    if not (qty.isascii() and qty.isdigit()) or len(qty) > 4 or not 1 <= int(qty) <= 100:
        raise orders.OrderError("Количество: число от 1 до 100.")
    out["qty"] = int(qty)
    if not out["code"] and not (out["width"] and out["profile"] and out["radius"]):
        raise orders.OrderError("Укажите артикул или размер (ширина, профиль, радиус).")
    return out


def describe(line: dict) -> str:
    size = "%s/%s R%s" % (line["width"], line["profile"], line["radius"]) if line["width"] else ""
    parts = [" ".join(p for p in (line["brand"], line["model"], size) if p) or ("артикул %s" % line["code"])]
    if line["season"]:
        parts.append(SEASON_NAMES[line["season"]])
    if line["studded"]:
        parts.append(STUD_NAMES[line["studded"]])
    parts.append("%d шт." % line["qty"])
    if line["any_brand"]:
        parts.append("можно другие бренды")
    if line["any_size"]:
        parts.append("можно другие размеры")
    return ", ".join(parts)


def client_text(card: dict) -> str:
    """The default words for the client when the tires he waits for are found: what he asked for, without the ticks of the manager."""
    lines = []
    for line in card["wants"]:
        size = "%s/%s R%s" % (line["width"], line["profile"], line["radius"]) if line["width"] else ""
        parts = [" ".join(p for p in (line["brand"], line["model"], size) if p) or ("артикул %s" % line["code"])]
        if line["season"]:
            parts.append(SEASON_NAMES[line["season"]])
        if line["studded"]:
            parts.append(STUD_NAMES[line["studded"]])
        lines.append("%s, %d шт" % (", ".join(parts), line["qty"]))                # the dot is the sentence's: «4 шт. Подскажите»
    return "Здравствуйте! Шины, которые вы ждали, появились в наличии: %s. Подскажите, оформляем заказ?" % "; ".join(lines)


def add_want(conn, card_id, fields: dict, now: str, author: str, commit: bool = True) -> int:
    """A line «Что нужно клиенту». `commit=False`: written with the caller's change (a new card and its line, all or nothing)."""
    card = orders._row(conn, card_id)                              # raises when there is no such card
    clean = _clean(fields)
    if card.get("wait_analogs"):                                   # «Можно другие бренды» of the order: the line allows them too (2026-11-26)
        clean["any_brand"] = 1
    if card.get("wait_other_sizes"):                               # «Можно другие размеры»: a neighbour size
        clean["any_size"] = 1
    keys = sorted(clean)
    cur = conn.execute("INSERT INTO order_want (order_id, %s, created_at) VALUES (?, %s, ?)" % (", ".join(keys), ", ".join("?" for _ in keys)),
                       [card_id] + [clean[k] for k in keys] + [now])
    orders.add_event(conn, card_id, now, author, "want", "Что нужно клиенту: %s" % describe(dict(clean, id=cur.lastrowid)))
    _confirmed(conn, card_id, author)
    if commit:
        conn.commit()
    return cur.lastrowid


def _get(conn, want_id) -> dict:
    row = conn.execute("SELECT %s FROM order_want WHERE id = ?" % COLUMNS, (want_id,)).fetchone()
    if row is None:
        raise orders.OrderError("Такой строки нет.")
    return _row(row)


def update_want(conn, want_id, fields: dict, now: str, author: str) -> None:
    line = _get(conn, want_id)
    clean = _clean({**line, **fields, "any_brand": fields.get("any_brand", line["any_brand"]), "any_size": fields.get("any_size", line["any_size"])})
    conn.execute("UPDATE order_want SET %s WHERE id = ?" % ", ".join("%s = ?" % k for k in sorted(clean)), [clean[k] for k in sorted(clean)] + [want_id])
    orders.add_event(conn, line["order_id"], now, author, "want", "Строка изменена: %s" % describe(dict(clean, id=want_id)))
    _confirmed(conn, line["order_id"], author)
    conn.commit()


def remove_want(conn, want_id, now: str, author: str) -> None:
    line = _get(conn, want_id)
    card = orders.get_card(conn, line["order_id"])
    if card["stage"]["code"] == "wait" and len(card["wants"]) <= 1 and not str(card.get("wait_wish") or "").strip():     # the wishes in words hold the stage too
        raise orders.OrderError("Это последняя строка: заказ на этапе «%s» без неё нельзя. Перенесите заказ на другой этап." % card["stage"]["name"])
    conn.execute("DELETE FROM order_want WHERE id = ?", (want_id,))
    orders.add_event(conn, line["order_id"], now, author, "want", "Строка убрана: %s" % describe(line))
    _confirmed(conn, line["order_id"], author)
    conn.commit()


def _confirmed(conn, card_id, author: str) -> None:
    """A person saved, changed or removed a line: the lines taken from the positions are theirs now (UNCONFIRMED off). No commit."""
    if author != AUTHOR:
        conn.execute("DELETE FROM app_state WHERE key = ?", (UNCONFIRMED % card_id,))


def _norm(text) -> str:
    return re.sub(r"\s+", "", str(text or "")).upper()


def _brand(offer) -> str:
    """The brand key of an offer without the prefix of a second supplier («S2:KUMHO» is KUMHO)."""
    return re.sub(r"^S\d+:", "", offer.brand_key)


def _same_size(line: dict, offer) -> bool:
    return (line["width"], line["profile"], line["radius"]) == (offer.width, offer.height, offer.diameter)


def _near_size(line: dict, offer) -> bool:
    return (offer.diameter == line["radius"] and abs(offer.width - line["width"]) <= NEIGHBOUR_WIDTH
            and abs(offer.height - line["profile"]) <= NEIGHBOUR_PROFILE)


def _terms_ok(line: dict, offer) -> bool:
    """Season and studs: the same for an exact tire and for an analog."""
    if line["season"] and offer.season.value != line["season"]:
        return False
    if line["studded"] and bool(offer.studded) != (line["studded"] == "yes"):
        return False
    return True


def _exact(line: dict, offer) -> bool:
    if offer.stock < line["qty"]:
        return False
    if line["code"] and _norm(offer.code) == _norm(line["code"]):
        return True
    if not (line["width"] and _same_size(line, offer) and _terms_ok(line, offer)):
        return False
    if line["brand"] and brand_key(line["brand"]) != _brand(offer):
        return False
    return not line["model"] or _norm(line["model"]) == _norm(offer.model_raw)


def _analog(line: dict, offer) -> bool:
    if offer.stock < line["qty"] or not line["width"] or not (line["any_brand"] or line["any_size"]) or not _terms_ok(line, offer):
        return False
    if not (_near_size(line, offer) if line["any_size"] else _same_size(line, offer)):
        return False
    return line["any_brand"] or not line["brand"] or brand_key(line["brand"]) == _brand(offer)


def _line_result(line: dict, offers: List) -> Optional[tuple]:
    for offer in offers:
        if _exact(line, offer):
            return "exact", offer
    for offer in offers:
        if _analog(line, offer):
            return "analog", offer
    return None


def _tag(conn, card_id, card: dict, kind: str, now: str) -> None:
    """The tag of the find, with its task or its message (once per stay): a manager who takes it off is not given it again; the exact find
    replaces the analog tag. The check keeps it current (_tag_now)."""
    tag = TAG_EXACT if kind == "exact" else TAG_ANALOG
    tags = [t for t in card["tags"] if t != TAG_ANALOG or kind != "exact"]
    if tag not in tags:
        tags.append(tag)
    if tags != card["tags"]:
        try:
            orders.update_card(conn, card_id, {"tags": ",".join(tags)}, now, AUTHOR)
        except orders.OrderError:                                  # ten tags already: the task or the message is there, the person is still told
            conn.rollback()
            logging.getLogger("tires_sync.order_wait").warning("card %s could not take the tag", card_id)


def _tag_now(conn, card_id, stay: str, kind: Optional[str], now: str) -> None:
    """The tag of the find says what is in stock now (the owner 2026-11-09): `kind` None (the list is not covered now) takes «Появилось» and
    «Есть аналоги» off and remembers it (TAG_OFF); covered again ("exact" or "analog"), the tag the check took off comes back. A tag the manager
    took off by hand is not remembered: it does not come back in this stay. The task and the message stay once per stay."""
    key = TAG_OFF % _token(card_id, stay)
    card = orders.get_card(conn, card_id)
    if kind is None:
        tags = [t for t in card["tags"] if t not in (TAG_EXACT, TAG_ANALOG)]
        if tags != card["tags"]:
            orders.update_card(conn, card_id, {"tags": ",".join(tags)}, now, AUTHOR, commit=False)
            store.set_state(conn, key, "1")                        # commits the tags with it
    elif store.get_state(conn, key):
        _tag(conn, card_id, card, kind, now)
        if any(t in (TAG_EXACT, TAG_ANALOG) for t in orders.get_card(conn, card_id)["tags"]):     # not given (ten tags): the next check tries again
            conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
            conn.commit()


def auto_on(conn) -> bool:
    """«Автоотправка предложений из листа ожидания» (the owner 2026-11-27): off, the offer is the manager's task with its words and the button."""
    return store.get_state(conn, AUTO_KEY) == "1"


def set_auto(conn, on: bool, now: str, author: str) -> bool:
    """The owner's switch; audited. True if it changed."""
    if auto_on(conn) == bool(on):
        return False
    if on:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, '1')", (AUTO_KEY,))
    else:
        conn.execute("DELETE FROM app_state WHERE key = ?", (AUTO_KEY,))
    store.write_audit(conn, now, author, "wait_autosend", {"on": bool(on)})
    conn.commit()
    return True


def _mark(conn, card_id, kind: str, found: List, now: str, notify=None, note: str = "", title: str = "") -> None:
    card = orders.get_card(conn, card_id)
    rule, title = (TASK_EXACT, title or TITLE_EXACT) if kind == "exact" else (TASK_ANALOG, title or TITLE_ANALOG)
    wanted = "; ".join(describe(w) for w in card["wants"])
    shown = "; ".join("%s (%d шт.)" % (o.name, o.stock) for o in found[:3]) or "см. чат заказа"
    body = "Заказ №%d, клиент %s. Ответственный: %s. Нужно: %s. В наличии: %s." % (
        card_id, card["client_name"] or card["client_phone"] or "—", card["responsible"], wanted.rstrip("."), shown)     # «4 шт.» ends the line
    if note:
        body += " " + note
    made = conn.execute(
        "INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (card_id, rule, card["entered_at"], "remind", "", card["stage_id"], "pending", title, body, "", now)).rowcount
    if made:
        orders.add_event(conn, card_id, now, AUTHOR, "rule", "Задача создана: %s" % title)
    conn.commit()
    if made:                                                       # the tag comes with the task, once per stay
        _tag(conn, card_id, card, kind, now)
    if made and notify is not None:                                # one alert per task: the next cycle finds the task and says nothing
        try:
            notify(card_id, title, body)
        except Exception:                                          # an alert that fails never stops the check
            conn.rollback()
            logging.getLogger("tires_sync.order_wait").warning("alert for card %s failed", card_id, exc_info=True)


def _same_code(line: dict, offer) -> bool:
    return bool(line["code"]) and _norm(offer.code) == _norm(line["code"])


def _matches(line: dict, stock: List) -> List:
    """The offers of a line: of its code when one has it (_exact also lets a line with a code through by its size, for the manager's task),
    else all the exact ones."""
    found = [o for o in stock if _exact(line, o)]
    return [o for o in found if _same_code(line, o)] or found


def _names_only_this_model(name: str, brand: str, model: str) -> bool:
    """The name has the model and nothing that could make it another one: besides the model only the brand and the common words. «Ice Zero» is
    not named by «Ice Zero 2», «Ice Zero FR» or «Super Ice Zero»: what is not known here leaves the choice to a person."""
    text = " ".join(re.sub(r"\d+ *ШТ\.?", " ", str(name or "").upper().replace(",", " ")).split())
    found = re.search(r"(?<![0-9A-ZА-ЯЁ])%s(?![0-9A-ZА-ЯЁ])" % re.escape(model), text)
    if not found:
        return False
    return (all(NAME_WORDS.fullmatch(w) or w in brand.split() or BEFORE_MODEL.fullmatch(w) for w in text[:found.start()].split())
            and all(NAME_WORDS.fullmatch(w) for w in text[found.end():].split()))


def _names_in_order(conn, card: dict, offer) -> List[str]:
    """The names the order has that name the model of the offer: of its positions, or of the ad the client wrote about."""
    names = [i["name"] for i in card.get("items") or []]
    names += [r[0] for r in conn.execute("SELECT item_title FROM avito_chat WHERE order_id = ?", (card["id"],))]
    model = " ".join(str(offer.model_raw or "").upper().split())
    return [str(n) for n in names if model and _names_only_this_model(n, _brand(offer), model)]


def _one_tire(conn, card: dict, line: dict, stock: List) -> str:
    """Why the line does not name one tire to offer without a person, "" when it does: its code in stock, its brand, season and model, or its
    brand and season when the one model in stock is the one named in the order, its studs not against that name (the owner 2026-11-05). One
    tire: the model, the season, the studs, the size, the indexes, runflat and XL all the same. An empty field of a line fits anything (_exact):
    «205/55 R16» of an ad's title would offer the first tire of that size of any season."""
    if line["code"] and not any(_same_code(line, o) for o in stock if _exact(line, o)):
        return "артикула %s нет в наличии, подходит только другая шина того же размера." % line["code"]
    if not line["code"] and not (line["brand"] and line["season"]):
        return "строка заказа не называет одну шину (нужен артикул, либо бренд и сезон)."
    found = _matches(line, stock)
    if len({(_brand(o), _norm(o.model_raw), o.season.value, bool(o.studded), o.width, o.height, o.diameter, _norm(o.speed), _norm(o.load), bool(o.runflat), bool(o.xl))
            for o in found}) != 1:
        return "строка заказа не называет одну шину: подходит несколько моделей или индексов."
    if line["code"]:
        return ""
    if not _norm(found[0].model_raw):
        return "у позиции %s не указана модель." % (found[0].code or found[0].goods_id)
    if not line["model"]:
        names = _names_in_order(conn, card, found[0])
        if not names:
            return "модель в наличии (%s) не совпадает с названием в заказе." % found[0].model_raw
        if any(studs_named(n) is not None and studs_named(n) != bool(found[0].studded) for n in names):
            return "шипы шины в наличии (%s) не те, что в названии в заказе." % found[0].model_raw
    return ""


def _is_mim(offer) -> bool:
    """A position of the first supplier, WebMIM: the others' ids begin with «s<number>-» (suppliers.load_all_parsed)."""
    return supplier_of_id(str(offer.goods_id)) == 1


def _offers(line: dict, stock: List, kind: str = "exact") -> List:
    """The offers of a line as it was found: exact (_matches), or its analogs (no exact one is in stock then: _line_result)."""
    return _matches(line, stock) if kind == "exact" else [o for o in stock if _analog(line, o)]


def _tire_key(o) -> tuple:
    return (_brand(o), _norm(o.model_raw), o.season.value, bool(o.studded), o.width, o.height, o.diameter, _norm(o.speed), _norm(o.load), bool(o.runflat), bool(o.xl))


def _one_analog(line: dict, stock: List) -> str:
    """Why the analogs of a line do not name one tire to offer without a person (the owner 2026-11-27: «появился аналог»), "" when they do."""
    found = _offers(line, stock, "analog")
    if len({_tire_key(o) for o in found}) != 1:
        return "подходит несколько аналогов: выберите сами."
    if not _norm(found[0].model_raw):
        return "у аналога %s не указана модель." % (found[0].code or found[0].goods_id)
    return ""


def _line_price(conn, line: dict, pick, stock: List, chat, price_of: PriceOf, left: Dict[str, int], kind: str = "exact") -> Tuple[object, float, str]:
    """(the offer to name, its price, "") or (None, 0, why): the price of WebMIM (the owner 2026-11-05: «приоритет у МИМ»); the others' only when
    WebMIM has no price or its stock went to an earlier order, and only when they agree and have what earlier orders left. Two prices in the
    group that decides: a person chooses."""
    found = [o for o in _offers(line, stock, kind) if o is pick or left.get(o.goods_id, o.stock) >= line["qty"]]
    groups = ([[o for o in found if _is_mim(o)]] if _is_mim(pick) else []) + [[o for o in found if not _is_mim(o)]]
    for group in groups:
        priced: Dict[float, object] = {}
        for each in group:
            try:
                price = float(price_of(each, chat) or 0)
            except Exception:                                      # no price is no message: the manager gets the task, the others go on
                conn.rollback()
                logging.getLogger("tires_sync.order_wait").warning("position %s of a waiting order has no price", each.code or each.goods_id, exc_info=True)
                price = 0
            if price > 0:
                priced.setdefault(price, each)
        if len(priced) > 1 and _is_mim(group[0]):                  # two WebMIM positions of one tire: the higher price (the owner 2026-11-05)
            price = max(priced)
            return priced[price], price, ""
        if len(priced) > 1:
            return None, 0, "у позиции %s разные цены у поставщиков: выберите сами." % pick.name
        if priced:
            price, offer = next(iter(priced.items()))
            return offer, price, ""
    return None, 0, "у позиции %s нет цены продажи." % (pick.code or pick.goods_id)


def _ad_price(conn, line: dict, offer, stock: List, chat, kind: str = "exact") -> Optional[float]:
    """The price of one tyre of the line in the ad of the account of the chat (order_offers.ad_prices, what the feed published; the files of the
    feed are only read). The message names a WebMIM position: the ad of that position only (the owner 2026-11-06: «работаем по МИМ, бери только
    их цену»). Else the highest of the positions of this tire in stock, whichever of them the client saw and whatever other orders hold of them.
    None when no ad of the account has it."""
    from . import order_offers
    found = [offer] if _is_mim(offer) else _offers(line, stock, kind)
    prices = order_offers.ad_prices(conn, order_offers.account_for(conn, chat_row=chat), [o.goods_id for o in found]) if found else {}
    return float(max(prices.values())) if prices else None


def _found_text(conn, lines: List[dict], picks: List, stock: List, chat, price_of: PriceOf, left: Dict[str, int],
                notes: Optional[List[str]] = None, kinds: Optional[List[str]] = None, gaps: Optional[List[str]] = None,
                card: Optional[dict] = None, now: Optional[str] = None, mark: bool = False) -> Tuple[str, str, list]:
    """The words for the client, "" and the positions they name [[position, pieces]]; or "", why they cannot go and []: nothing goes with an
    empty name or price or a placeholder left, nor with a price nobody can tell (_line_price). The price of a piece is never below the price of
    the ad of the account of the chat (the owner 2026-11-05: «можем продавать дороже», never cheaper than the ad): below it, the ad's; the ad
    not known, the price as it is and a line in `notes` for the order's journal. `kinds` (per line, "exact" or "analog"): an analog in it is
    the text «появился аналог» (WAIT_ANALOG). `gaps` given: a price nobody can tell is PRICE_GAP in the words and its why is added there
    (the form of TITLE_PRICE: the manager types the price; such words never go by themselves). The owner's text may also have the order's
    variables (order_templates.VARIABLES, the owner 2026-12-01), filled from `card`: a value the order lacks means nothing goes by itself;
    `mark` (the form): «[name of the value]» in its place, a draft routes_chats never sends."""
    key = message_texts.WAIT_ANALOG if kinds and "analog" in kinds else message_texts.WAIT_FOUND
    body = message_texts.body(conn, key)
    used = set(templates.PLACEHOLDER.findall(body))
    if not {"name", "price"} <= used or not used <= set(message_texts.entry(key)["variables"]) or (used - {"name", "price"} and card is None):
        return "", "в шаблоне «%s» нужны {name} и {price}, остальные подстановки — только из списка шаблона." % message_texts.entry(key)["name"], []
    items: List[tuple] = []
    held: Dict[str, int] = {}
    for index, (line, pick) in enumerate(zip(lines, picks)):
        kind = kinds[index] if kinds else "exact"
        offer, price, why = _line_price(conn, line, pick, stock, chat, price_of, left, kind)
        if why and gaps is None:
            return "", why, []
        if why:
            gaps.append(why)
            offer, price = pick, None
        else:
            floor = _ad_price(conn, line, offer, stock, chat, kind)
            if floor is None and notes is not None:
                notes.append("Цена объявления позиции %s не определена: в сообщении о наличии расчётная цена %s ₽." % (
                    offer.code or offer.goods_id, templates.money(price)))
            elif floor is not None and price < floor:
                price = floor
        name = " ".join(str(offer.name_orig or offer.name or "").split())
        if not name:
            return "", "у позиции %s нет наименования." % (offer.code or offer.goods_id), []
        held[offer.goods_id] = held.get(offer.goods_id, 0) + line["qty"]
        own = sum(l["qty"] for l, p in zip(lines, picks) if p is offer)    # what this order took of it itself; the rest is what earlier orders left
        if held[offer.goods_id] > left.get(offer.goods_id, offer.stock) + own:     # two lines of one tire, named from the other supplier
            return "", "остатка позиции %s не хватает на все строки заказа." % (offer.code or offer.goods_id), []
        if (name, price) not in items:                             # two lines of one position: it is named once
            items.append((name, price))
    shown = [PRICE_GAP if p is None else templates.money(p) + " ₽" for _n, p in items]
    if len(set(shown)) == 1:
        price_text = shown[0]
    else:                                                          # in the order of the names: a price is not left out because another has it
        price_text = "%s и %s" % (", ".join(shown[:-1]), shown[-1])
    values = {"name": ", ".join(n for n, _p in items), "price": price_text}
    text = templates.PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), body)
    if used - {"name", "price"}:                                  # the order's variables: the same values as every other template
        text, missing = templates.render(conn, card, text, now, mark=mark)
        if missing and not mark:
            return "", "в заказе не хватает: %s." % ", ".join(missing), []
        if missing:
            return text, "", [[g, q] for g, q in held.items()]
    if "{" in text or "}" in text or templates.unfilled(text):
        return "", "в тексте осталась незаполненная подстановка.", []
    return text, "", [[g, q] for g, q in held.items()]


def form_text(conn, card: dict, offers: Iterable, price_of: Optional[PriceOf], chat_row=None, kind: str = "exact") -> str:
    """The words of the form of the task «Позиция появилась: предложите клиенту» (the owner 2026-11-05): those the message by itself would have,
    the name and the price of a piece (_found_text), priced for the chat `chat_row` the form sends to; PRICE_GAP for a price nobody can tell
    (TITLE_PRICE, the owner 2026-11-27); the words of the lines (client_text) when the tire cannot be told now. `kind` "analog": the task
    «Есть аналоги», the words «появился аналог». A person may change them; nothing goes without the press."""
    fallback = client_text(card)
    if price_of is None or not card["wants"]:
        return fallback
    try:
        stock = [o for o in offers if o.stock >= 1]
        lines = card["wants"]
        kinds = None
        if kind == "analog":
            results = [_line_result(line, stock) for line in lines]
            if any(r is None for r in results):
                return fallback
            kinds, picks = [r[0] for r in results], [r[1] for r in results]
            if any(_one_tire(conn, card, line, stock) if k == "exact" else _one_analog(line, stock) for line, k in zip(lines, kinds)):
                return fallback
        else:
            if any(_one_tire(conn, card, line, stock) for line in lines):
                return fallback
            picks, _holder = _take(lines, stock, {}, {})
            if picks is None:
                return fallback
        text, _why, _held = _found_text(conn, lines, picks, stock, chat_row, price_of, {}, kinds=kinds, gaps=[], card=card, mark=True)
        return text or fallback
    except Exception:                                              # a form is never broken by its words
        conn.rollback()
        logging.getLogger("tires_sync.order_wait").warning("the words of the form of card %s", card.get("id"), exc_info=True)
        return fallback


def _token(card_id, stay) -> str:
    return "wait-%d-%s" % (card_id, re.sub(r"\D", "", stay or ""))


def _state(conn, card_id) -> str:
    """Where this stay in the stage stands: "told" (the message went), "task" (the manager has it to offer, or closed it having offered),
    "closed" (the task was skipped, or the manager pressed «Клиент отказался» after sending its words), "" (nothing yet). "told" and "task" hold
    the tires against younger orders."""
    stay = conn.execute("SELECT entered_at FROM order_card WHERE id = ?", (card_id,)).fetchone()[0] or ""
    if conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'chat' AND text LIKE ? AND at >= ? LIMIT 1", (card_id, TOLD + "%", stay)).fetchone():
        return "told"
    task = conn.execute("SELECT status FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_EXACT, stay)).fetchone()
    if task is None:
        return "off" if _off_now(conn, card_id, stay, False) else ""
    if task[0] == "skipped" or conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ? AND result = ?",
                                            (card_id, TASK_SILENT, stay, REFUSED)).fetchone():    # «Клиент отказался» (client_refused)
        return "closed"
    return "task"


def _take(lines: List[dict], stock: List, left: Dict[str, int], first: Dict[str, tuple]) -> Tuple[Optional[List], Optional[tuple]]:
    """The offers of an order out of what earlier orders left in this cycle (`left`, per position; WebMIM first). (the offers, None); or (None, the
    order that holds the tires), (None, None) when its own lines alone are more than there is: then nothing is taken."""
    taken: Dict[str, int] = {}
    picks = []
    for line in lines:
        found = sorted(_matches(line, stock), key=lambda o: not _is_mim(o))
        pick = next((o for o in found if left.get(o.goods_id, o.stock) - taken.get(o.goods_id, 0) >= line["qty"]), None)
        if pick is None:
            return None, next((first[o.goods_id] for o in found if o.goods_id in first), None)
        picks.append(pick)
        taken[pick.goods_id] = taken.get(pick.goods_id, 0) + line["qty"]
    for goods_id, qty in taken.items():
        offer = next(o for o in picks if o.goods_id == goods_id)
        left[goods_id] = left.get(goods_id, offer.stock) - qty
    return picks, None


def _queued(conn, card_id, holder: tuple, now: str) -> None:
    """The mark of an order behind another for the same tires (the owner 2026-11-05), once per stay and per the order ahead of it."""
    text = {"told": QUEUED_TOLD, "off": QUEUED_OFF}.get(holder[1], QUEUED_TASK) % holder[0]
    stay = conn.execute("SELECT entered_at FROM order_card WHERE id = ?", (card_id,)).fetchone()[0] or ""
    if not conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'chat' AND text = ? AND at >= ? LIMIT 1", (card_id, text, stay)).fetchone():
        orders.add_event(conn, card_id, now, AUTHOR, "chat", text, level="yellow")
        conn.commit()


def _tell_client(conn, card_id, lines: List[dict], picks: List, stock: List, now: str, deliver, price_of: Optional[PriceOf], may_send: bool = True,
                 left: Optional[Dict[str, int]] = None, kinds: Optional[List[str]] = None) -> Optional[Tuple[str, str]]:
    """Everything the client waits for is here: «появилось в наличии» in the order's chat, by chats.send_reply, the send mark being the order
    and the moment it entered the stage. None: no task is due (it went and the journal has it; it went earlier in this stay; outside the
    working hours, or past the limit of a cycle (not `may_send`), the next cycle looks again). Else the task is due: (the words for its body, its title): why the client was not written to
    (the line does not name one tire, no chat, no price, a failed send), or, when it may have gone, TITLE_CHECK, which has no form of sending
    and says not to send a second one; the sync that delivers it closes it (`delivered`). A task of this stay already: nothing goes."""
    from . import chats, order_manager
    card = orders.get_card(conn, card_id)
    stay = card["entered_at"] or ""
    analog = bool(kinds) and "analog" in kinds
    if card["stage"]["code"] != "wait":                            # moved while the check was sending to the others
        return None
    if conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_ANALOG if analog else TASK_EXACT, stay)).fetchone():
        return "", ""
    if _told(conn, card_id, stay, TOLD) or (analog and _told(conn, card_id, stay, TOLD_ANALOG)):
        return None
    if not message_texts.enabled(conn, message_texts.WAIT_ANALOG if analog else message_texts.WAIT_FOUND):
        _off(conn, card, lines, picks, stock, kinds, analog, now)  # ТЗ 108: switched off: no message, no task with it (nor «позвоните»);
        return None                                                # the tag and the hold of the tires as when it is on
    chat, why = order_manager._client_chat(conn, card_id)
    if chat is None:                                               # no Avito chat: a person calls (the owner 2026-11-27), whatever the lines are
        return _call_note(conn, card, lines, picks, stock, price_of, kinds, why), TITLE_CALL_ANALOG if analog else TITLE_CALL
    for index, line in enumerate(lines):
        why = _one_tire(conn, card, line, stock) if not kinds or kinds[index] == "exact" else _one_analog(line, stock)
        if why:
            return NOT_SENT % why, ""
    if not analog and _told(conn, card_id, stay, TOLD_ANALOG):    # the mark of the stay went with the analog: the exact tire is the manager's
        return NOT_SENT % "в этом ожидании клиенту уже ушло предложение аналога, предложите эту позицию сами.", ""
    if deliver is None or price_of is None:
        return NOT_SENT % "ключи Авито недоступны.", ""
    hours = order_manager.duty_settings(conn)["hours"]
    if not may_send or not hours[0] <= int(now[11:13]) < hours[1]:    # the cycle runs all night: the client is not woken, nor the manager for a price
        return None
    if chats._unread(conn, chat):                                  # our message would count as the answer and wipe «Клиент написал»
        return NOT_SENT % "клиент написал в чат и ждёт ответа.", ""
    notes: List[str] = []
    gaps: List[str] = []
    text, why, held = _found_text(conn, lines, picks, stock, chat, price_of, left or {}, notes, kinds, gaps, card=card, now=now)
    if why:
        return NOT_SENT % why, ""
    if gaps:                                                       # no price: the manager types it in the form and sends (the owner 2026-11-27)
        return NOT_SENT % gaps[0] + " Впишите цену в текст сообщения вместо «%s» и нажмите «Отправить клиенту в чат Авито»." % PRICE_GAP, (
            TITLE_ANALOG if analog else TITLE_PRICE)
    if not auto_on(conn):                                          # the owner's switch off (by default): the manager sends it with one press
        return AUTO_OFF, ""
    if store.get_state(conn, UNCONFIRMED % card_id):               # lines no person saw (lines_from_items): the manager sends it
        return UNCONFIRMED_NOTE, ""
    token = _token(card_id, stay)
    key = SENT_TEXT % token                                        # the words that go: the history has these, the price may change before it is written
    store.set_state(conn, key, text)
    if analog:                                                     # `delivered` knows the offer of an analog by this
        store.set_state(conn, KIND % token, "analog")
    store.set_state(conn, HELD % token, json.dumps(held))         # the tires the client is offered are held, an analog's too (the review 2026-11-27)
    if notes:                                                      # an unknown outcome delivered later (`delivered`) writes them then
        store.set_state(conn, NOTES % token, json.dumps(list(dict.fromkeys(notes))))
    status, why, _copy = order_manager.send_to_client(conn, card, text, token, deliver, now)
    what = "предложение аналога" if analog else "«появилось в наличии»"
    if status == "sent":
        orders.add_event(conn, card_id, now, AUTHOR, "chat", (TOLD_ANALOG if analog else TOLD) + text, level="green")
        _notes(conn, card_id, token, stay, now)
        conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
        conn.commit()
        _tag(conn, card_id, card, "analog" if analog else "exact", now)
        return None
    if status == "failed":
        conn.execute("DELETE FROM app_state WHERE key IN (?, ?, ?, ?)", (key, HELD % token, NOTES % token, KIND % token))
        orders.add_event(conn, card_id, now, AUTHOR, "chat", "Сообщение клиенту %s не отправлено: %s" % (what, why), level="red")
        conn.commit()
        return NOT_SENT % why, ""
    mark = conn.execute("SELECT status FROM chat_send_log WHERE token = ?", (token,)).fetchone()
    mark = mark[0] if mark else ""
    said = why if mark in ("retry", "lost") else "%s. Проверьте чат Авито заказа: если сообщения там нет, напишите клиенту, повторно не отправляйте." % why
    orders.add_event(conn, card_id, now, AUTHOR, "chat", "Сообщение клиенту %s: %s" % (what, said), level="yellow" if mark == "retry" else "red")
    conn.commit()
    return "Сообщение клиенту %s: %s" % (what, said), TITLE_CHECK


def _off_now(conn, card_id, stay: str, analog: bool) -> bool:
    """ТЗ 108: the find of this stay was marked while its text is off (OFF_EXACT / OFF_ANALOG), and the text is still off. Switched on again,
    the find is offered as usual at the next check."""
    key = message_texts.WAIT_ANALOG if analog else message_texts.WAIT_FOUND
    return not message_texts.enabled(conn, key) and _told(conn, card_id, stay, OFF_ANALOG if analog else OFF_EXACT)


def _off(conn, card: dict, lines: List[dict], picks: List, stock: List, kinds, analog: bool, now: str, hold: bool = True) -> None:
    """The find while «появилось в наличии» / «предложение аналога» is off (ТЗ 108): once per stay a grey line of the journal, the tag of the
    find (as with its task or its message) and the tires held for this order (OFF_HELD) when each line names one tire; nothing goes to the
    client, no task. The later checks find the mark (_off_now) and do nothing more."""
    stay = card["entered_at"] or ""
    if _told(conn, card["id"], stay, OFF_ANALOG if analog else OFF_EXACT):
        return
    clear = not any(_one_tire(conn, card, line, stock) if not kinds or kinds[index] == "exact" else _one_analog(line, stock)
                    for index, line in enumerate(lines))
    held: Dict[str, int] = {}
    for line, pick in zip(lines, picks):
        held[pick.goods_id] = held.get(pick.goods_id, 0) + line["qty"]
    key = OFF_HELD % _token(card["id"], stay)
    if hold and clear and held:
        conn.execute("INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)", (key, json.dumps([[g, q] for g, q in held.items()])))
    else:
        conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
    orders.add_event(conn, card["id"], now, AUTHOR, "chat", (OFF_ANALOG if analog else OFF_EXACT) + ".", level="grey")
    conn.commit()
    _tag(conn, card["id"], card, "analog" if analog else "exact", now)


def _told(conn, card_id, stay: str, prefix: str = "") -> bool:
    """The journal has the send of this stay: `prefix` TOLD («появилось в наличии») or TOLD_ANALOG; "" either."""
    return any(conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'chat' AND text LIKE ? AND at >= ? LIMIT 1",
                            (card_id, p + "%", stay or "")).fetchone() for p in ([prefix] if prefix else [TOLD, TOLD_ANALOG]))


def _form_analog(conn, card_id, stay: str, now: str) -> None:
    """The words of the task «Есть аналоги» a manager sent from its form are the offer of an analog of this stay (TOLD_ANALOG, once): the
    exact tire found later is not offered a second time by itself (the review 2026-11-27)."""
    if _told(conn, card_id, stay, TOLD_ANALOG):
        return
    task = conn.execute("SELECT id FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_ANALOG, stay)).fetchone()
    if task is None:
        return
    log = conn.execute("SELECT chat_row, message_id FROM chat_send_log WHERE token = ? AND status = 'sent'", ("o%dt%d" % (card_id, task[0]),)).fetchone()
    if log is None:
        return
    words = conn.execute("SELECT text FROM avito_message WHERE chat_row = ? AND message_id = ?", (log[0], log[1])).fetchone() if log[1] else None
    orders.add_event(conn, card_id, now, AUTHOR, "chat", TOLD_ANALOG + (words[0] if words and words[0] else "отправлено менеджером из задачи «%s»" % TITLE_ANALOG),
                     level="green")
    conn.commit()


def _analog_holds(conn, card_id, stay: str) -> Optional[str]:
    """The tires of the offer of an analog that went by itself (or may have gone: its task TITLE_CHECK) in this stay, as HELD keeps them; None
    when it holds nothing (the switch off, a failed send, a task skipped)."""
    token = _token(card_id, stay)
    if _off_now(conn, card_id, stay, True):                        # ТЗ 108: marked while off: its tires are held as an offer's
        return store.get_state(conn, OFF_HELD % token)
    said = store.get_state(conn, HELD % token)
    if not said or store.get_state(conn, KIND % token) != "analog":
        return None
    if _told(conn, card_id, stay, TOLD_ANALOG):
        return said
    task = conn.execute("SELECT status FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_ANALOG, stay)).fetchone()
    return said if task is not None and task[0] != "skipped" else None


def _call_note(conn, card: dict, lines: List[dict], picks: List, stock: List, price_of: Optional[PriceOf], kinds, why: str) -> str:
    """The words of the task «позвоните клиенту» (no Avito chat, the owner 2026-11-27): the client's name and phone, the positions of the order,
    what appeared with its price when it can be told (the price of the main account's ad, else the price of the order form)."""
    analog = bool(kinds) and "analog" in kinds
    shown = []
    for index, (line, pick) in enumerate(zip(lines, picks)):
        kind = kinds[index] if kinds else "exact"
        price = None
        if price_of is not None:
            try:
                offer, price, said = _line_price(conn, line, pick, stock, None, price_of, {}, kind)
                floor = _ad_price(conn, line, offer, stock, None, kind) if not said else None
                price = None if said else max(price, floor or 0)
                pick = offer if not said else pick
            except Exception:                                      # a call is made with or without the price
                conn.rollback()
                price = None
        name = " ".join(str(pick.name_orig or pick.name or pick.code or "").split())
        shown.append("%s%s (%d шт. нужно, в наличии %d), цена %s" % ("аналог " if kind == "analog" else "", name, line["qty"], pick.stock,
                                                                    templates.money(price) + " ₽ за штуку" if price else "не определена"))
    items = "; ".join("%s — %d шт." % (i["name"], i["qty"]) for i in card.get("items") or []) or "позиций нет"
    from . import order_chain
    has_chat = conn.execute("SELECT 1 FROM avito_chat WHERE order_id = ? LIMIT 1", (order_chain.chat_order(conn, card["id"]),)).fetchone() is not None
    head = "Написать в чат Авито из панели нельзя" if has_chat else "Чата Авито нет"       # a chat whose account does not send (the review 2026-11-27)
    return ("%s (%s): позвоните клиенту и сообщите, что %s. Клиент: %s, телефон %s. Состав заказа: %s. Появилось: %s." % (
        head, (why or "чат не найден").rstrip("."),"появился аналог" if analog else "нужные шины появились в наличии", card["client_name"] or "имя не указано",
        card["client_phone"] or "не указан", items, "; ".join(shown) or "см. позиции в наличии"))


def _notes(conn, card_id, token: str, stay: str, now: str) -> None:
    """The journal lines kept for a send (the ad's price not known: the price as it is), written once it went (the owner 2026-11-06), once per
    stay; then forgotten. No commit."""
    for note in json.loads(store.get_state(conn, NOTES % token) or "[]"):
        if not conn.execute("SELECT 1 FROM order_event WHERE order_id = ? AND kind = 'chat' AND text = ? AND at >= ? LIMIT 1", (card_id, note, stay)).fetchone():
            orders.add_event(conn, card_id, now, AUTHOR, "chat", note, level="yellow")
    conn.execute("DELETE FROM app_state WHERE key = ?", (NOTES % token,))


def delivered(conn, token: str, text: str, now: str, how: str) -> None:
    """The minute's sync delivered «появилось в наличии» after an unknown outcome or a 402, or found it in the chat, or a press sent it again:
    the task of that stay made meanwhile is done; the order's history has the words that went, once per stay (chats._close_task)."""
    found = re.fullmatch(r"wait-(\d+)-(\d*)", str(token or ""))
    if not found:
        return
    card_id = int(found.group(1))
    analog = store.get_state(conn, KIND % token) == "analog"      # the offer of an analog: its task and its own record
    for task_id, stay in conn.execute("SELECT id, entered_at FROM order_task WHERE order_id = ? AND rule_id = ? AND status = 'pending'",
                                      (card_id, TASK_ANALOG if analog else TASK_EXACT)).fetchall():
        if re.sub(r"\D", "", stay or "") == found.group(2):
            conn.execute("UPDATE order_task SET status = 'done', result = ?, done_at = ? WHERE id = ?", (how, now, task_id))
    row = conn.execute("SELECT entered_at FROM order_card WHERE id = ?", (card_id,)).fetchone()
    prefix = TOLD_ANALOG if analog else TOLD
    if row and re.sub(r"\D", "", row[0] or "") == found.group(2) and not _told(conn, card_id, row[0] or "", prefix):     # another stay: its own marks
        orders.add_event(conn, card_id, now, AUTHOR, "chat", prefix + (text or store.get_state(conn, SENT_TEXT % token) or how), level="green")
        _notes(conn, card_id, token, row[0] or "", now)
    conn.execute("DELETE FROM app_state WHERE key IN (?, ?)", (SENT_TEXT % token, NOTES % token))     # another stay, or told already: not written
    conn.commit()


NOT_AN_ANSWER = "('system', 'deleted', 'call')"    # avito_message.kind: a call in the chat («Звонок через Авито»: missed, rejected or one that took
                                                   # place, the status only in its words) is no answer; the talk is, by the calls (avito_call.answered)


def _answered(conn, log) -> bool:
    """A message of the client in the chat after ours (`log`: chat_row, message_id, at of the send); a call in the chat is not one."""
    ours = conn.execute("SELECT ts FROM avito_message WHERE chat_row = ? AND message_id = ?", (log[0], log[1])).fetchone() if log[1] else None
    since = max(ours[0] if ours else 0, int(datetime.fromisoformat(log[2]).replace(tzinfo=timezone(timedelta(hours=3))).timestamp()))
    return conn.execute("SELECT 1 FROM avito_message WHERE chat_row = ? AND direction = 'in' AND kind NOT IN %s AND ts > ? LIMIT 1" % NOT_AN_ANSWER,
                        (log[0], since)).fetchone() is not None


def answer_of(text) -> str:
    """The client's answer to the offer, read only when it is a bare «Да» or «Нет» (the owner 2026-11-27: any case, spaces, a dot): "yes",
    "no"; anything else is "" and goes to the manager."""
    word = re.sub(r"[\s.]+", " ", str(text or "")).strip().casefold()
    return {"да": "yes", "нет": "no"}.get(word, "")


def _reply_log(conn, card_id, stay):
    """The send of this stay the client answers: the one that went by itself, else the words a manager sent from the form of the task
    «Позиция появилась» / «Есть аналоги» (its mark «o<order>t<task>»). None when nothing went."""
    log = conn.execute("SELECT chat_row, message_id, at FROM chat_send_log WHERE token = ? AND status = 'sent'", (_token(card_id, stay),)).fetchone()
    if log is not None:
        return log
    for (task_id,) in conn.execute("SELECT id FROM order_task WHERE order_id = ? AND rule_id IN (?, ?) AND entered_at = ? ORDER BY id",
                                   (card_id, TASK_EXACT, TASK_ANALOG, stay)).fetchall():
        log = conn.execute("SELECT chat_row, message_id, at FROM chat_send_log WHERE token = ? AND status = 'sent'", ("o%dt%d" % (card_id, task_id),)).fetchone()
        if log is not None:
            return log
    return None


def _first_answer(conn, log, card_id) -> Optional[Tuple[str, bool]]:
    """(the words of the client's first message in the chat after ours, whether they answer our offer); None when there is none
    (`log`: chat_row, message_id, at of the send). They answer it only when nothing of ours went to the chat between (no message of a manager
    nor of the system, nor a send of the panel to it: «Доставка нужна?» — «Нет» is no answer to the offer) and the chat is still the
    order's (the review 2026-11-27); else they are the manager's."""
    ts, _at = _since(conn, log)
    row = conn.execute("SELECT text, ts, at FROM avito_message WHERE chat_row = ? AND direction = 'in' AND kind NOT IN %s AND ts > ? ORDER BY ts, id LIMIT 1"
                       % NOT_AN_ANSWER, (log[0], ts)).fetchone()
    if row is None:
        return None
    ours = conn.execute("SELECT 1 FROM avito_message WHERE chat_row = ? AND direction = 'out' AND kind != 'system' AND ts > ? AND ts <= ? "
                        "AND message_id != ? LIMIT 1", (log[0], ts, row[1], log[1] or "")).fetchone()
    pending = conn.execute("SELECT 1 FROM chat_send_log WHERE chat_row = ? AND at > ? AND at <= ? AND status != 'failed' LIMIT 1",
                           (log[0], log[2], row[2])).fetchone()      # our own send has the very `at` of the log
    linked = conn.execute("SELECT 1 FROM avito_chat WHERE id = ? AND order_id = ?", (log[0], card_id)).fetchone()
    return str(row[0] or ""), not ours and not pending and linked is not None


def _close_wait(conn, card: dict, stay: str, now: str) -> str:
    """«Нет» of the client (the owner 2026-11-27): the waiting is closed by the existing way of the panel, the stage «Отмена» with the reason
    NO_REASON («другое»: the client is not marked «Неблагонадёжный»), the rules of «Отмена» asleep (nothing more goes to the client); the task
    TITLE_NO (done) and the journal say so. "" when it moved, else why not (the caller gives the manager the task)."""
    stage = orders.role_stage(conn, "cancel", card)
    if stage is None:
        return "в воронке нет этапа отмены"
    conn.execute("INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at, done_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (card["id"], TASK_REPLY, stay, "remind", "", card["stage_id"], "done", TITLE_NO,
                                                       "Клиент ответил «Нет» на предложение из листа ожидания.", "заказ переведён в «%s»" % stage["name"], now, now))
    orders.add_event(conn, card["id"], now, AUTHOR, "rule", "Клиент ответил «Нет» на предложение из листа ожидания: ожидание закрыто, заказ переводится в «%s»." % stage["name"])
    try:
        moved = orders.move_card(conn, card["id"], stage["id"], now, AUTHOR, changes={"cancel_reason": NO_REASON}, fire_rules=False)
    except orders.OrderError as err:                               # the move rolled back the task and the record with it
        return str(err)
    if not moved:
        conn.rollback()
        return "заказ уже перенесли"
    return ""


def replies(conn, now: str, notify=None) -> int:
    """The client's first message in the chat after the offer of this stay (by itself or from the form), while the order is still in that stay
    in the stage, read once (the owner 2026-11-27, answer_of): a bare «Да» is the task TITLE_YES and the tag TAG_YES (the order stays in the
    stage, its tires held); a bare «Нет» closes the waiting (_close_wait); anything else is the task TITLE_REPLY, as before (2026-11-05).
    Run by the minute's sync. `notify(card_id, title, body)` once per task. Returns how many were made."""
    made = 0
    rows = conn.execute("SELECT c.id, c.entered_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'wait'").fetchall()
    for card_id, stay in rows:
        try:
            log = _reply_log(conn, card_id, stay)
            if log is None or conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_REPLY, stay)).fetchone():
                continue
            first = _first_answer(conn, log, card_id)
            if first is None:
                continue
            card = orders.get_card(conn, card_id)
            from . import order_arrived
            answer = answer_of(first[0]) if first[1] else ""         # we wrote in between, or the chat moved: the manager's
            body = "Заказ №%d, клиент %s. Ответственный: %s. Ответ клиента в чате заказа: %s" % (
                card_id, card["client_name"] or card["client_phone"] or "—", card["responsible"], order_arrived._link(conn, card_id))
            title = TITLE_REPLY
            if answer == "no":
                why = _close_wait(conn, card, stay, now)
                if not why:
                    made += 1
                    if notify is not None:
                        notify(card_id, TITLE_NO, body)
                    continue
                body += " Клиент ответил «Нет», но закрыть ожидание не вышло: %s. Закройте его сами." % why.rstrip(".")
            elif answer == "yes":
                title = TITLE_YES
                body += " Клиент ответил «Да»: свяжитесь с ним и оформите заказ."
            if conn.execute("INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (card_id, TASK_REPLY, stay, "remind", "", card["stage_id"], "pending", title, body, "", now)).rowcount:
                orders.add_event(conn, card_id, now, AUTHOR, "rule", "Задача создана: %s" % title)
                conn.commit()
                made += 1
                if answer == "yes" and TAG_YES not in card["tags"]:
                    try:
                        orders.update_card(conn, card_id, {"tags": ",".join(card["tags"] + [TAG_YES])}, now, AUTHOR)
                    except orders.OrderError:                      # ten tags already: the task is there
                        conn.rollback()
                if notify is not None:
                    notify(card_id, title, body)
            conn.commit()
        except Exception:                                          # one card, or an alert that fails, never stops the others nor the sync
            conn.rollback()
            logging.getLogger("tires_sync.order_wait").warning("the reply of the client of card %s could not be looked at", card_id, exc_info=True)
    return made


def _since(conn, log) -> Tuple[int, str]:
    """The moment of a send (`log`: chat_row, message_id, at): the time of our message in the chat, at least that of the send; and the send's at."""
    ours = conn.execute("SELECT ts FROM avito_message WHERE chat_row = ? AND message_id = ?", (log[0], log[1])).fetchone() if log[1] else None
    return max(ours[0] if ours else 0, int(datetime.fromisoformat(log[2]).replace(tzinfo=timezone(timedelta(hours=3))).timestamp())), log[2]


def _answered_anywhere(conn, card: dict, log) -> bool:
    """The client answered after the send (the owner 2026-11-05): a message in the chat of the send, in another chat of the order or of the
    order's client (client_chat), or a call the panel has (avito_call) of the order, of its client (client_call) or from the order's phone.
    A call is an answer only when the talk took place (`answered`: calls._keep sets it from talkDuration > 0; the owner 2026-11-06): a missed
    call, or one seen still ringing, is not; nor is the record of a call Avito puts in the chat (NOT_AN_ANSWER)."""
    from . import connections
    ts, at = _since(conn, log)
    rows = {log[0]} | {r[0] for r in conn.execute("SELECT id FROM avito_chat WHERE order_id = ?", (card["id"],))}
    rows |= {r[0] for r in conn.execute("SELECT l.chat_row FROM client_order o JOIN client_chat l ON l.client_id = o.client_id WHERE o.order_id = ?", (card["id"],))}
    if conn.execute("SELECT 1 FROM avito_message WHERE chat_row IN (%s) AND direction = 'in' AND kind NOT IN %s AND ts > ? LIMIT 1"
                    % (",".join("?" * len(rows)), NOT_AN_ANSWER), sorted(rows) + [ts]).fetchone():
        return True
    if conn.execute("SELECT 1 FROM avito_call k WHERE k.answered = 1 AND k.call_at > ? AND (k.order_id = ? OR k.id IN (SELECT l.call_row FROM client_order o JOIN client_call l "
                    "ON l.client_id = o.client_id WHERE o.order_id = ?)) LIMIT 1", (at, card["id"], card["id"])).fetchone():
        return True
    phone = connections.normalize_phone(card.get("client_phone"))
    return bool(phone) and any(connections.normalize_phone(b) == phone for (b,) in conn.execute(
        "SELECT buyer_phone FROM avito_call WHERE answered = 1 AND call_at > ? AND buyer_phone LIKE ?", (at, "%" + phone[-10:])))


def _silent_send(conn, card_id, stay) -> Tuple[Optional[tuple], bool]:
    """The send «Клиент молчит» counts from in this stay: ((chat_row, message_id, at), True) for «появилось в наличии» that went by itself and
    holds the tires; ((…), False) for the words a manager sent from the form of the task «Позиция появилась» (its mark «o<order>t<task>»: the
    tires are held by that task, _state «task», until «Клиент отказался»); (None, False) when nothing went."""
    token = _token(card_id, stay)
    log = conn.execute("SELECT chat_row, message_id, at FROM chat_send_log WHERE token = ? AND status = 'sent'", (token,)).fetchone()
    if log is not None:
        return (log, True) if _state(conn, card_id) == "told" and store.get_state(conn, HELD % token) else (None, False)
    task = conn.execute("SELECT id FROM order_task WHERE order_id = ? AND rule_id = ? AND entered_at = ?", (card_id, TASK_EXACT, stay)).fetchone()
    if task is None:
        return None, False
    log = conn.execute("SELECT chat_row, message_id, at FROM chat_send_log WHERE token = ? AND status = 'sent'", ("o%dt%d" % (card_id, task[0]),)).fetchone()
    return log, False


def silent(conn, now: str, notify=None) -> int:
    """«Клиент молчит 3 дня» (the owner 2026-11-05): «появилось в наличии» went by itself and the tires are held for the order, or a manager sent
    the words of the form of the task (the tires are not held then), and the client has not answered since (_answered_anywhere), SILENT_DAYS
    calendar days after the send: one task for the responsible per stay in the stage, made and told only in the working hours. The tires are not
    let go and the client is sent nothing; after the words sent by hand the task is BY_HAND and has «Клиент отказался» (client_refused). Run by
    the minute's sync. Returns how many were made."""
    from . import order_arrived, order_manager
    hours = order_manager.duty_settings(conn)["hours"]
    if not hours[0] <= int(now[11:13]) < hours[1]:
        return 0
    made = 0
    rows = conn.execute("SELECT c.id, c.entered_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'wait'").fetchall()
    for card_id, stay in rows:
        try:
            log, held = _silent_send(conn, card_id, stay)
            if log is None:
                continue
            if (datetime.fromisoformat(now[:10]) - datetime.fromisoformat(log[2][:10])).days < SILENT_DAYS:
                continue
            if conn.execute("SELECT 1 FROM order_task WHERE order_id = ? AND rule_id IN (?, ?) AND entered_at = ?", (card_id, TASK_SILENT, TASK_REPLY, stay)).fetchone():
                continue
            card = orders.get_card(conn, card_id)
            if _answered_anywhere(conn, card, log):
                continue
            day = "%s.%s.%s" % (log[2][8:10], log[2][5:7], log[2][:4])
            if held:
                said = ("Сообщение о наличии ушло %s, клиент не ответил. Шины придержаны за ним и сами не снимаются: пока заказ на этапе «%s», они его."
                        % (day, card["stage"]["name"]))
            else:                                                  # the owner 2026-11-06: held too, until the manager lets them go
                said = ("Сообщение о наличии отправлено вручную %s, клиент не ответил. Шины придержаны за этим заказом, пока менеджер не снимет: "
                        "если клиент отказался, нажмите «Клиент отказался», и их получит следующий заказ в очереди." % day)
            body = "Заказ №%d, клиент %s. Ответственный: %s. %s Если клиент ответил по телефону или в другом чате, нажмите «Клиент ответил». Чат заказа: %s" % (
                card_id, card["client_name"] or card["client_phone"] or "—", card["responsible"], said, order_arrived._link(conn, card_id))
            if conn.execute("INSERT OR IGNORE INTO order_task (order_id, rule_id, entered_at, kind, arg, stage_id, status, title, body, result, created_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (card_id, TASK_SILENT, stay, "remind", "" if held else BY_HAND, card["stage_id"], "pending",
                                                              TITLE_SILENT, body, "", now)).rowcount:
                orders.add_event(conn, card_id, now, AUTHOR, "rule", "Задача создана: %s" % TITLE_SILENT)
                conn.commit()
                made += 1
                if notify is not None:
                    notify(card_id, TITLE_SILENT, body)
            conn.commit()
        except Exception:                                          # one card, or an alert that fails, never stops the others nor the sync
            conn.rollback()
            logging.getLogger("tires_sync.order_wait").warning("the silence of the client of card %s could not be looked at", card_id, exc_info=True)
    return made


ANSWERED = "клиент ответил по телефону или в другом чате"
BY_HAND = "manual"                                   # order_task.arg of «Клиент молчит» after the words sent by hand: it has «Клиент отказался»
REFUSED = "клиент отказался, шины за заказом сняты"  # order_task.result of «Клиент отказался»: _state lets the tires go


def client_answered(conn, task_id, now: str, author: str) -> None:
    """«Клиент ответил» of the task «Клиент молчит» (the owner 2026-11-05): the task is done, the order's journal has who pressed it; the task is
    one per stay, so no other comes in this stay. Raises OrderError for another task or one already closed."""
    from . import order_engine
    task = order_engine.get_task(conn, task_id)
    if task["rule_id"] != TASK_SILENT:
        raise orders.OrderError("«Клиент ответил» есть только у задачи «%s»." % TITLE_SILENT)
    if task["status"] != "pending":
        raise orders.OrderError("Эта задача уже обработана.")
    done = conn.execute("UPDATE order_task SET status = 'done', result = ?, done_at = ? WHERE id = ? AND status = 'pending'", (ANSWERED, now, task_id))
    if done.rowcount != 1:
        conn.commit()
        raise orders.OrderError("Эта задача уже обработана.")
    orders.add_event(conn, task["order_id"], now, author, "rule", "%s: Клиент ответил (по телефону или в другом чате), задача закрыта." % TITLE_SILENT)
    conn.commit()


def client_refused(conn, task_id, now: str, author: str) -> None:
    """«Клиент отказался» of the task «Клиент молчит» after the words sent by hand (the owner 2026-11-06): the task is done, the order's journal
    has who pressed it, and the tires are no longer held for this order in this stay (_state «closed»): the next order in the queue is told the
    usual way at the next pass of check. The stage, the tags and the tires of the order stay; the client is sent nothing. Raises OrderError for
    another task, the task after a message that went by itself, or one already closed."""
    from . import order_engine
    task = order_engine.get_task(conn, task_id)
    if task["rule_id"] != TASK_SILENT or task["arg"] != BY_HAND:
        raise orders.OrderError("«Клиент отказался» есть только у задачи «%s» после сообщения, отправленного вручную." % TITLE_SILENT)
    if task["status"] != "pending":
        raise orders.OrderError("Эта задача уже обработана.")
    done = conn.execute("UPDATE order_task SET status = 'done', result = ?, done_at = ? WHERE id = ? AND status = 'pending'", (REFUSED, now, task_id))
    if done.rowcount != 1:
        conn.commit()
        raise orders.OrderError("Эта задача уже обработана.")
    orders.add_event(conn, task["order_id"], now, author, "rule", "%s: Клиент отказался, шины за заказом сняты, задача закрыта." % TITLE_SILENT)
    from . import clients, order_sheet
    if order_sheet.realization(orders.get_card(conn, task["order_id"]), conn) == order_sheet.NOT_BOUGHT:
        clients.mark_order_refusal(conn, task["order_id"], now, author)    # the owner 2026-11-28: the tag for «Н» only
    conn.commit()


def check(conn, offers: Iterable, now: str, notify=None, deliver=None, price_of: Optional[PriceOf] = None, max_sends: int = MAX_SENDS) -> Dict[str, List[int]]:
    """Look at every card in «Ожидает наличие» against the offers in stock. Returns {"exact": [card ids], "analogs": [card ids]}.
    Found exactly: the client is written to by `deliver` (chats.send_reply of the chat's account) with the price from `price_of` (_tell_client);
    the task only when that cannot go. Marking is once per stay in the stage (the task); the tag follows the stock each check (_tag_now). `notify(card_id, title, body)` is
    called once for each new task.
    Stock enough for fewer orders than wait for it (the owner 2026-11-05): the order that waits longest goes first and holds the tires, counted
    across the orders of this cycle: while it stays in this stay in the stage after its message or its task, unless the task was skipped.
    Left the stage or the stock no longer enough for it, the next order gets its message at the next cycle. Until then that one has the mark
    QUEUED_TOLD or QUEUED_TASK and no task. An order whose line does not name one tire (_one_tire) is the manager's and holds nothing. Stock
    for all: all go. At most `max_sends` messages a cycle, the longest waiting first; the rest
    hold their tires and go at the next one."""
    offers = list(offers)
    stock = [o for o in offers if o.stock >= 1]
    out: Dict[str, List[int]] = {"exact": [], "analogs": []}
    cards = []
    stays: Dict[int, str] = {}
    for card_id, stay in conn.execute("SELECT c.id, c.entered_at FROM order_card c JOIN order_stage s ON s.id = c.stage_id WHERE s.code = 'wait' ORDER BY c.entered_at, c.id").fetchall():
        try:                                                       # a cycle cut off in the send: settled whatever the stock is now
            token = _token(card_id, stay)
            log = conn.execute("SELECT status FROM chat_send_log WHERE token = ?", (token,)).fetchone()
            analog = store.get_state(conn, KIND % token) == "analog"
            if log and log[0] == "sent" and not _told(conn, card_id, stay, TOLD_ANALOG if analog else TOLD):
                delivered(conn, token, "", now, "отправлено")
            elif log and log[0] in ("sending", "unknown", "retry", "lost") and (analog or not _state(conn, card_id)):      # it may have gone: never the form
                _mark(conn, card_id, "analog" if analog else "exact", [], now, notify, CUT_OFF, TITLE_CHECK)
            _form_analog(conn, card_id, stay, now)
        except Exception:
            conn.rollback()
            logging.getLogger("tires_sync.order_wait").warning("the send of card %s could not be settled", card_id, exc_info=True)
        lines = list_wants(conn, card_id)
        if not lines:
            try:
                lines = lines_from_items(conn, card_id, offers, now)
            except Exception:                                      # an order whose positions cannot be read stays as it was
                conn.rollback()
                logging.getLogger("tires_sync.order_wait").warning("the positions of card %s could not become lines", card_id, exc_info=True)
        results = [_line_result(line, stock) for line in lines]
        covered = bool(lines) and all(r is not None for r in results)
        kind = ("exact" if all(r[0] == "exact" for r in results) else "analogs") if covered else ""
        if stock:                                                  # no stock at all is a failed unload, not «шин нет»: the tags stay
            try:
                _tag_now(conn, card_id, stay, {"exact": "exact", "analogs": "analog"}.get(kind), now)
            except Exception:                                      # a tag that cannot change never stops the check
                conn.rollback()
                logging.getLogger("tires_sync.order_wait").warning("the tag of card %s could not change", card_id, exc_info=True)
        if not covered:
            continue                                               # a part of the set is no sale: nothing is marked
        out[kind].append(card_id)
        cards.append((card_id, kind, lines, [r[1] for r in results], [r[0] for r in results]))
        stays[card_id] = stay
    log = logging.getLogger("tires_sync.order_wait")
    left: Dict[str, int] = {}
    first: Dict[str, tuple] = {}
    states: Dict[int, str] = {}
    sends = [0]

    def counted(row, text, token):
        sends[0] += 1
        return deliver(row, text, token)

    def hold(picks, card_id, state):
        """Taken means held at once: a failure later in the same card does not give its tires to the next one."""
        for pick in picks:
            if first.setdefault(pick.goods_id, (card_id, state))[0] == card_id:
                first[pick.goods_id] = (card_id, state)

    def take_held(said, card_id, state):
        for goods_id, qty in json.loads(said):
            offer = next((o for o in stock if o.goods_id == goods_id), None)
            if offer is not None and left.get(goods_id, offer.stock) >= qty:
                left[goods_id] = left.get(goods_id, offer.stock) - qty
                first.setdefault(goods_id, (card_id, state))

    def named(card_id, lines):
        card = orders.get_card(conn, card_id)
        return not any(_one_tire(conn, card, line, stock) for line in lines)
    for card_id, kind, lines, _found, _kinds in cards:             # those already told or being offered hold their tires, however long the others wait
        try:                                                       # the offer of an analog holds its tires too (the review 2026-11-27)
            said = _analog_holds(conn, card_id, stays[card_id])
            if said:
                take_held(said, card_id, "told")
        except Exception:
            conn.rollback()
            log.warning("card %s could not be looked at", card_id, exc_info=True)
        if kind == "exact":
            try:
                states[card_id] = _state(conn, card_id)
                said = store.get_state(conn, HELD % _token(card_id, stays[card_id]))
                if states[card_id] in ("told", "task") and said:     # the client was told of these, whatever else fits the line by now
                    take_held(said, card_id, states[card_id])
                elif states[card_id] == "off":                     # ТЗ 108: found while the text is off: held as if it had gone
                    said = store.get_state(conn, OFF_HELD % _token(card_id, stays[card_id]))
                    if said:
                        take_held(said, card_id, "off")
                elif states[card_id] == "task" and named(card_id, lines):
                    picks, _holder = _take(lines, stock, left, first)
                    hold(picks or [], card_id, states[card_id])
            except Exception:
                conn.rollback()
                log.warning("card %s could not be looked at", card_id, exc_info=True)
                states[card_id] = "closed"
    for card_id, kind, lines, found, kinds in cards:
        try:
            if kind == "analogs":                                  # the offer «появился аналог» (the owner 2026-11-27), held as the exact one
                if _analog_holds(conn, card_id, stays[card_id]) or _told(conn, card_id, stays[card_id], TOLD_ANALOG):
                    continue                                       # offered in this stay: its tires are held above, nothing more goes
                need: Dict[str, int] = {}
                for o, line in zip(found, lines):
                    need[o.goods_id] = need.get(o.goods_id, 0) + line["qty"]
                busy = any(first.get(g, (card_id,))[0] != card_id or left.get(g, next(o.stock for o in found if o.goods_id == g)) < q
                           for g, q in need.items())               # an earlier order holds them, or what is left is short: the manager's
                if busy and not message_texts.enabled(conn, message_texts.WAIT_ANALOG):     # ТЗ 108: no task with its text; the tag, no hold
                    _off(conn, orders.get_card(conn, card_id), lines, found, stock, kinds, True, now, hold=False)
                    told = None
                else:
                    told = (NOT_SENT % "этих шин не хватает: их придержали за другим заказом листа ожидания.", "") if busy else _tell_client(
                        conn, card_id, lines, found, stock, now, None if deliver is None else counted, price_of, sends[0] < max_sends, left, kinds)
                if told is not None:
                    _mark(conn, card_id, "analog", found, now, notify, told[0], told[1])
                said = _analog_holds(conn, card_id, stays[card_id])
                if said:                                           # went (or may have): the next orders of this cycle do not get them
                    take_held(said, card_id, "told")
                continue
            if states[card_id]:
                continue
            clear = named(card_id, lines)
            picks, holder = _take(lines, stock, left, first) if clear else (found, None)
            if picks is None:                                      # no holder: its own lines are more than there is, short stock: nothing
                if holder is not None and holder[1]:               # the order ahead waits for the working hours: nothing to say yet
                    _queued(conn, card_id, holder, now)
                continue
            if clear:
                hold(picks or [], card_id, "")
            told = _tell_client(conn, card_id, lines, picks, stock, now, None if deliver is None else counted, price_of, sends[0] < max_sends, left)
            if told is not None:
                _mark(conn, card_id, "exact", picks or found, now, notify, told[0], told[1])
            if clear:
                state = _state(conn, card_id)
                hold(picks or [], card_id, state)
                said = store.get_state(conn, HELD % _token(card_id, stays[card_id]))
                if said:                                           # named another position than the one taken (WebMIM had no price): that one is what is held
                    for pick, line in zip(picks, lines):
                        left[pick.goods_id] += line["qty"]
                    take_held(said, card_id, state)
        except Exception:                                          # a card that cannot be marked (ten tags already, a broken one) must not stop the others
            conn.rollback()
            log.warning("card %s was found but could not be marked", card_id, exc_info=True)
    out["exact"].sort()
    out["analogs"].sort()
    return out


# ---- from a chat: «Клиент ждёт эту шину» ---------------------------------------------------------------------------------------------------

DEFAULT_QTY = 4
SIZE_IN_TITLE = re.compile(r"(?<!\d)(\d{3})\s*[/ ]\s*(\d{2})\s*(?:[/ ]\s*|Z?[RР]\s*|-\s*)(\d{2})(?!\d)", re.IGNORECASE)      # the Latin R and the Cyrillic Р


def _offer_brand(offer) -> str:
    return re.sub(r"^S\d+:", "", offer.brand_key)


def line_from_offer(offer) -> dict:
    """What a client who asked about this tire waits for: its brand, model, size, season and studs (the quantity is the default four)."""
    season = offer.season.value if offer.season.value in SEASON_NAMES else ""                      # a season the supplier did not name is left to the manager
    return {"brand": _offer_brand(offer), "model": " ".join(str(offer.model_raw or "").split()), "width": offer.width, "profile": offer.height,
            "radius": offer.diameter, "season": season, "studded": "yes" if offer.studded else "no", "qty": DEFAULT_QTY}


def line_from_title(title: str, brands: Iterable[str]) -> dict:
    """What can be read from the title of an ad that is not in our catalog: the size always, the brand when it is a known one, season and studs
    when the title says so. Nothing is guessed: what is not there stays empty."""
    text = str(title or "")
    out = {"qty": DEFAULT_QTY}
    found = SIZE_IN_TITLE.search(text)
    if found:
        out.update(width=int(found.group(1)), profile=int(found.group(2)), radius=int(found.group(3)))
    upper = " ".join(text.upper().split())
    for brand in sorted({b for b in brands if b}, key=len, reverse=True):
        if re.search(r"(?<![0-9A-ZА-ЯЁ])%s(?![0-9A-ZА-ЯЁ])" % re.escape(brand.upper()), upper):
            out["brand"] = brand
            break
    low = text.lower()
    if "всесезон" in low:
        out["season"] = "all"
    elif "зимн" in low or "зима" in low:
        out["season"] = "winter"
    elif "летн" in low or "лето" in low:
        out["season"] = "summer"
    said = studs_named(text)                                                   # the one set of stud rules (webmim)
    if said is not None:
        out["studded"] = "yes" if said else "no"
    return out


def resolve_line(offers: Iterable, fields: dict) -> dict:
    """Season and studs of a manual line: a tire the catalog knows gets them from the catalog; one it does not know must be given by the manager."""
    fields = dict(fields)
    size = (_number(fields.get("width"), "Ширина", 100, 400), _number(fields.get("profile"), "Профиль", 20, 100), _number(fields.get("radius"), "Радиус", 10, 30))
    offers = list(offers)
    brand = brand_key(str(fields.get("brand") or "")) if str(fields.get("brand") or "").strip() else ""
    keys = {_offer_brand(o) for o in offers}
    if brand and brand not in keys:                                    # «Nokian» for «NOKIAN TYRES»: the typed name is the first word(s) of exactly one known brand
        starts = [k for k in keys if k.startswith(brand + " ")]
        if len(starts) == 1:
            brand = starts[0]
            fields["brand"] = brand
    model = _norm(fields.get("model"))
    known = [o for o in offers if o.season.value in SEASON_NAMES and all(size) and (o.width, o.height, o.diameter) == size and (not brand or _offer_brand(o) == brand)
             and (not model or _norm(o.model_raw) == model)]
    seasons = {o.season.value for o in known}
    season = str(fields.get("season") or "").strip()
    if not season:
        if len(seasons) == 1:
            season = next(iter(seasons))
        elif len(seasons) > 1:
            raise orders.OrderError("В каталоге есть такой размер в нескольких сезонах (%s): выберите сезон." % ", ".join(SEASON_NAMES[s] for s in sorted(seasons)))
        else:
            raise orders.OrderError("Выберите сезон: такой шины нет в каталоге.")
    if not str(fields.get("studded") or "").strip():
        studs = {("yes" if o.studded else "no") for o in known if o.season.value == season}
        fields["studded"] = next(iter(studs)) if len(studs) == 1 else ""
    fields["season"] = season
    return fields


# ---- from the catalog: «В лист ожидания» (the owner 2026-10-24) ----------------------------------------------------------------------------

SAME_LINE = ("brand", "model", "code", "width", "profile", "radius", "season", "studded", "qty")


def _phone_key(phone) -> str:
    """The same number however it is typed: «+7 900 …», «8 900 …», «900 …» are the last ten digits."""
    return re.sub(r"\D", "", str(phone or ""))[-10:]


def catalog_line(offer, fields: dict) -> dict:
    """The line of a position of the catalog: brand, model, size, season and studs of the position; the quantity and the two ticks from the
    window; the season from the window only when the position has none (then it must be chosen)."""
    line = line_from_offer(offer)
    line["qty"] = fields.get("qty") if str(fields.get("qty") or "").strip() else DEFAULT_QTY
    line["any_brand"], line["any_size"] = _flag(fields.get("any_brand")), _flag(fields.get("any_size"))
    line["code"] = str(offer.code or "").strip()                       # the position itself: its indexes, runflat and XL are not in the line
    if not line["season"]:
        line["season"] = str(fields.get("season") or "").strip()
        if not line["season"]:
            raise orders.OrderError("Выберите сезон: у этой позиции он не указан.")
    if not (line["width"] and line["profile"] and line["radius"]):
        raise orders.OrderError("У позиции не указан размер: добавьте клиента в лист ожидания из карточки заказа.")
    return line


def waiting_card(conn, phone: str, clean: dict) -> Optional[int]:
    """An open card in «Ожидает наличие» of the same phone with the same line: the client already waits for this tire."""
    key = _phone_key(phone)
    if not key:
        return None
    for card_id, card_phone in conn.execute("SELECT c.id, c.client_phone FROM order_card c JOIN order_stage s ON s.id = c.stage_id "
                                            "WHERE s.code = 'wait' ORDER BY c.id"):
        if _phone_key(card_phone) != key:
            continue
        for w in list_wants(conn, card_id):
            if all(w[k] == clean[k] for k in SAME_LINE) and w["any_brand"] == bool(clean["any_brand"]) and w["any_size"] == bool(clean["any_size"]):
                return card_id
    return None


def wait_from_catalog(conn, offer, fields: dict, now: str, author: str) -> tuple:
    """«В лист ожидания» from the catalog: a new order right in «Ожидает наличие» with the client's name and phone (both needed), the point
    and the comment of the window and one line of the position. All or nothing; the rules of the stage run after it is saved, as for any
    new order. Returns (id of the order, True), or (id of the order that already waits for this tire with this phone, False): no second one."""
    name = orders._clean("client_name", fields.get("client_name"), conn)
    phone = orders._clean("client_phone", fields.get("client_phone"), conn)
    if not name:
        raise orders.OrderError("Укажите имя клиента.")
    if not phone:
        raise orders.OrderError("Укажите телефон клиента.")
    line = catalog_line(offer, fields)
    clean = _clean(line)                                               # raises for a bad window before anything is made
    card = {"client_name": name, "client_phone": phone, "point_id": fields.get("point_id"), "comment": fields.get("comment"),
            "responsible": orders.default_responsible(conn)}
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")                                    # two tabs pressing at once: the second sees the first one's order
    try:
        found = waiting_card(conn, phone, clean)
        if found is not None:
            conn.rollback()
            return found, False
        stage = next((s for s in orders.list_stages(conn) if s["code"] == "wait"), None)
        if stage is None:
            raise orders.OrderError("В воронке нет этапа «Ожидает наличие».")
        card_id = orders.create_card(conn, card, now, author, commit=False, stage=stage)
        add_want(conn, card_id, line, now, author, commit=False)
        orders.add_event(conn, card_id, now, author, "want", "Из каталога: %s (код %s)" % (offer.name, offer.code or offer.goods_id))
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    orders._fire_rules(conn, card_id, now, ())
    return card_id, True
