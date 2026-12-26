"""The contacts of the bot «as in other bots» (the owner 2026-12-25, variant Б of the scenario; the switch «contacts» of bot_setup, off by
default — then bot_order.collect_contacts asks the name and the phone as before). Telegram only: Max keeps the way of before.

- the name is not asked: the one of the Telegram profile; empty or with no letter — «Как к вам обращаться?»; the summary has «Изменить имя»;
- the phone: Telegram's own button «Отправить мой номер» (request_contact) under the chat, removed after; a number written by hand is taken
  too; a contact of another person (contact.user_id ≠ from.id) — «это номер другого человека, верно?»;
- the consent in the same step: the text of the scenario + «Текст согласия» (the text of the panel); kept in bot_consent: the dialog, the
  time, the version of the text (bot_setup.consent_version: +1 at each change of it), how (the button / written);
- a buyer whose phone and consent of this version are known: «Имя: Анна, телефон …45-67. Всё верно?» — «Да» / «Изменить»;
- «удалите мои данные»: a task to the people of the requests (nothing is deleted by itself), a neutral answer.

Every text is of «Подключения → Боты → Ответы и заказ»."""
from __future__ import annotations

import re
from typing import List, Optional

from . import bot, clients, store

CONSENT_LABEL = "📄 Текст согласия"
NAME_MAX = 60
FORGET = re.compile(r"удал\w*\s+(?:все\s+|всё\s+)?(?:мои|мой|мою|моих)\s+(?:персональн\w+\s+)?(?:данн|номер|телефон|контакт)"
                    r"|забуд\w*\s+(?:меня|мой\s+номер|мои\s+данные)|отзыва\w*\s+(?:своё\s+|свое\s+|моё\s+|мое\s+)?согласи", re.IGNORECASE)


def on(conn, d: dict) -> bool:
    from . import bot_setup
    return d.get("transport") == "tg" and bot_setup.on(conn, "contacts")


def _text(conn, key: str) -> str:
    from . import bot_setup
    return bot_setup.text(conn, key)


def profile_name(d: dict) -> str:
    name = " ".join(str(d.get("name") or "").split())[:NAME_MAX]
    return name if any(ch.isalpha() for ch in name) else ""


def masked(phone: str) -> str:
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return "…%s-%s" % (digits[-4:-2], digits[-2:]) if len(digits) >= 4 else clients.display(phone)


def has_consent(conn, d: dict) -> bool:
    from . import bot_setup
    row = conn.execute("SELECT version FROM bot_consent WHERE dialog_id = ? AND phone = ? ORDER BY id DESC LIMIT 1",   # the consent for this very phone
                       (d["id"], d.get("phone") or "")).fetchone()
    return row is not None and int(row[0]) == bot_setup.consent_version(conn)


def ask_phone(conn, d: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    co["step"] = "phone"
    return [{"text": _text(conn, "contact_ask"), "ask_phone": True, "consent": True, "buttons": [[("Текст согласия", "cs:show")]]}]


def ask_name(conn, d: dict) -> List[bot.Out]:
    from . import bot_order
    d["state"]["co"]["step"] = "name"
    return [{"text": _text(conn, "name_ask"), "buttons": [bot_order.cancel_row()]}]


def collect(conn, d: dict) -> Optional[List[bot.Out]]:
    """The name and the phone of the flow; None — both are there (the caller goes on: the address, the summary)."""
    from . import bot_order
    state = d["state"]
    co = state["co"]
    if not co.get("name"):
        name = "" if co.get("name_edit") else (profile_name({"name": state.get("client_name")}) or profile_name(d))
        if not name:
            return ask_name(conn, d)
        co["name"] = name
    if co.get("phone_ok"):
        return None
    if d["phone"] and not co.get("change") and has_consent(conn, d):
        co["step"] = "known"
        text = _text(conn, "known").replace("{name}", co["name"]).replace("{phone}", masked(d["phone"]))
        return [{"text": text, "buttons": [[("Да", "kc:y"), ("Изменить", "kc:n")], bot_order.cancel_row()]}]
    return ask_phone(conn, d)


def known(conn, d: dict, value: str, items) -> List[bot.Out]:
    """«Да» — the known name and phone are taken; «Изменить» — the phone is asked again (the name is changed in the summary)."""
    from . import bot_order
    co = d["state"]["co"]
    if value == "y":
        co["phone_ok"] = True
        return bot_order.collect_contacts(conn, d, items)
    co["change"] = True
    return ask_phone(conn, d)


def show_consent(conn, d: dict) -> List[bot.Out]:
    co = d["state"].get("co") or {}
    out = {"text": _text(conn, "consent")}
    if d["state"].get("pending") and co.get("step") != "phone":     # «Позвоните мне» / a number outside the checkout: the number asked again
        out.update(ask_phone=True, consent=True)
    elif co.get("step") == "phone":
        out.update(ask_phone(conn, d)[0], text=_text(conn, "consent"))
        out.pop("buttons", None)
    return [out]


def take_phone(conn, d: dict, phone: str, how: str, own, items, now: str) -> List[bot.Out]:
    """A number of the step «phone»: by the button (own: True / False — of another person / None — unknown) or written (how «typed»)."""
    co = d["state"]["co"]
    if not phone:
        out = ask_phone(conn, d)
        out[0]["text"] = "Не похоже на номер телефона. " + out[0]["text"]
        return out
    if own is False:
        co.update(step="foreign", phone_wait=phone)
        return [{"text": _text(conn, "foreign") + "\n" + clients.display(phone), "remove_kb": True,
                 "buttons": [[("Да, верно", "pc:y"), ("Нет, отправлю свой", "pc:n")], [("Отменить", "co:x")]]}]
    return accept(conn, d, phone, how, items, now)


def foreign(conn, d: dict, value: str, items, now: str) -> List[bot.Out]:
    co = d["state"]["co"]
    phone = co.pop("phone_wait", "")
    if value == "y" and phone:
        return accept(conn, d, phone, "contact_other", items, now)
    return ask_phone(conn, d)


def record(conn, d: dict, phone: str, how: str, now: str) -> None:
    """The consent of the number sent after the text of the consent: kept with the version of the text and how it came."""
    from . import bot_setup
    version = bot_setup.consent_version(conn)
    conn.execute("INSERT INTO bot_consent (dialog_id, at, version, how, phone) VALUES (?,?,?,?,?)", (d["id"], now, version, how, phone))
    store.write_audit(conn, now, "bot", "bot_consent", {"dialog": d["id"], "version": version, "how": how})


def accept(conn, d: dict, phone: str, how: str, items, now: str) -> List[bot.Out]:
    from . import bot_order
    co = d["state"]["co"]
    d["phone"] = phone
    record(conn, d, phone, how, now)
    co.update(phone_ok=True)
    co.pop("change", None)
    out = bot_order.collect_contacts(conn, d, items)
    out[0]["remove_kb"] = True
    return out


def edit_name(conn, d: dict) -> List[bot.Out]:
    co = d["state"].get("co")
    if not co or co.get("step") != "confirm":
        return [{"text": "%s, чтобы оформить заказ." % bot.pick_hint(conn), "menu": True}]
    co.update(name="", name_edit=True)
    return ask_name(conn, d)


def change_phone(conn, d: dict) -> List[bot.Out]:
    co = d["state"]["co"]
    co.pop("phone_ok", None)
    co["change"] = True
    return ask_phone(conn, d)


def forget(conn, d: dict, text: str, now: str) -> List[bot.Out]:
    """«Удалите мои данные»: a task «Другое» to each of the people of the requests (the dialog, the phone), the bell; nothing deleted here."""
    from . import critical, site_api, tasks
    if str(d["state"].get("forget_at") or "")[:10] == now[:10]:     # one request a day per dialog: no spam of the tasks
        return [{"text": _text(conn, "forget_done"), "menu": True}]
    d["state"]["forget_at"] = now
    to = bot.recipients(conn)
    client_id = clients._by_phone(conn, d["phone"]) if d["phone"] else None
    where = bot.TRANSPORTS.get(d["transport"], d["transport"])
    who = bot._who(d) or "без имени"
    made = []
    for login in to:
        made.append(tasks.add(conn, kind="other", title="Бот: покупатель просит удалить его данные — %s" % who,
                              due_at=site_api.due_of("asap", now), note="Бот %s, диалог №%d («Чаты → Бот»): «%s»" % (where, d["id"], text[:200]),
                              now=now, author="bot", assignee=login, owner_login=to[0] if to else "owner", client_id=client_id or None))
    if to:
        critical.note(conn, to, "Бот %s: покупатель просит удалить его данные (%s). Задача в «Задачах»." % (where, who), now)
    store.write_audit(conn, now, "bot", "bot_forget", {"dialog": d["id"], "tasks": made, "to": to})
    return [{"text": _text(conn, "forget_done"), "menu": True}]
