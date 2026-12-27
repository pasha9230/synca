"""The request of a partner in the bot (the scenario 2026-12-25, «Заявка партнёра (B2B)»; the switch «partners» of bot_setup, off by default):
only by the link /start partner, never in the menu. The same fields as the site's form «Стать партнёром»: the formats (several may be
chosen: «Продаю шины без склада», «Пункт выдачи шин», «Передаю клиентов») → the point and its address → the contacts (bot_order.
collect_contacts, the one step of the contacts) → the summary → «Отправить заявку» → «B2B → Заявки» (b2b_clients.add_lead, site_id
«bot:<dialog>:<time>», the comment «Бот …»); the bell and Telegram (bot_ask 'lead') — to the people of the bot's requests. The answer: «Заявка принята. Менеджер перезвонит и расскажет условия.» — no percents, no terms.
A second press of «Отправить заявку» makes no second request (the same site_id)."""
from __future__ import annotations

from typing import List

from . import bot, clients, store

FORMATS = (("sell", "Продаю шины без склада"), ("pickup", "Пункт выдачи шин"), ("refer", "Передаю клиентов"))
LABELS = dict(FORMATS)


def _cancel():
    from . import bot_order
    return bot_order.cancel_row()


def _formats_out(conn, co: dict, lead: str = "") -> List[bot.Out]:
    from . import bot_setup
    chosen = co.get("formats") or []
    rows = [[(("✓ " if key in chosen else "") + label, "pt:f:" + key)] for key, label in FORMATS]
    rows.append([("Дальше »", "pt:next")])
    rows.append(_cancel())
    return [{"text": ((lead + "\n") if lead else "") + bot_setup.text(conn, "partner_hello"), "buttons": rows}]


def start(conn, d: dict) -> List[bot.Out]:
    d["state"]["co"] = {"flow": "partner", "step": "pf", "formats": []}
    return _formats_out(conn, d["state"]["co"])


def button(conn, d: dict, value: str) -> List[bot.Out]:
    co = d["state"].get("co") or {}
    if co.get("step") != "pf":
        return [{"text": "Эта кнопка устарела.", "menu": True}]
    if value.startswith("f:") and value[2:] in LABELS:
        chosen = co.setdefault("formats", [])
        if value[2:] in chosen:
            chosen.remove(value[2:])
        else:
            chosen.append(value[2:])
        return _formats_out(conn, co)
    if value == "next":
        if not co.get("formats"):
            return _formats_out(conn, co, "Выберите хотя бы один вариант.")
        co["step"] = "paddr"
        return [{"text": "Напишите название точки и адрес, например «Шиномонтаж, ул. Примерная, 1».", "buttons": [_cancel()]}]
    return _formats_out(conn, co)


def take_address(conn, d: dict, text: str) -> List[bot.Out]:
    from . import b2b_clients, bot_order
    co = d["state"]["co"]
    address = " ".join(str(text or "").split())[:b2b_clients.LEAD_TEXT_MAX["address"]]
    if len(address) < 3 or not any(ch.isalpha() for ch in address):
        return [{"text": "Напишите название точки и адрес словами.", "buttons": [_cancel()]}]
    co["address"] = address
    co["name"] = ""                                             # the contact person is asked (collect_contacts), the name of the point is not him
    return bot_order.collect_contacts(conn, d, None)


def summary(conn, d: dict) -> List[bot.Out]:
    import secrets
    co = d["state"]["co"]
    co.update(step="confirm", token=secrets.token_hex(6))
    lines = ["Проверьте заявку:", "Как хотите работать: " + ", ".join(LABELS[f] for f in co.get("formats") or []),
             "Точка и адрес: " + co.get("address", ""), "Имя: " + co.get("name", ""), "Телефон: " + clients.display(d["phone"])]
    from . import bot_order
    return [{"text": "\n".join(lines), "buttons": [[("✅ Отправить заявку", "pk:" + co["token"])]] + bot_order.edit_rows(conn, d)}]


def confirm(conn, d: dict, token: str, now: str) -> List[bot.Out]:
    """The request → «B2B → Заявки» once per press (site_id of the dialog and the summary's token), a row of the bell."""
    from . import b2b_clients, bot_setup, critical
    state = d["state"]
    done = state.get("partner_sent") or {}
    if done.get("token") == token:                              # a second press: the same request
        return [{"text": bot_setup.text(conn, "partner_done"), "menu": True}]
    co = state.get("co") or {}
    if co.get("flow") != "partner" or co.get("step") != "confirm" or co.get("token") != token:
        return [{"text": "Эта кнопка устарела.", "menu": True}]
    where = bot.TRANSPORTS.get(d["transport"], d["transport"])
    site_id = "bot:%d:%s" % (d["id"], token)
    comment = "Бот %s, диалог №%d («Чаты → Бот»)%s." % (where, d["id"], (", @" + d["username"]) if d.get("username") else "")
    data = {"site_id": site_id, "name": co.get("name", "")[:b2b_clients.LEAD_TEXT_MAX["name"]], "phone": d["phone"],
            "address": co.get("address", ""), "formats": list(co.get("formats") or []), "comment": comment, "created_at": now}
    rid, made = b2b_clients.add_lead(conn, data, now)
    if made:
        from . import bot_ask
        to = bot.recipients(conn)                           # the people of the bot's requests (the owner 2026-12-26), not the site's
        told = "Заявка партнёра из бота %s: %s, %s — %s. Открыть: B2B → Заявки." % (
            where, data["name"], clients.display(d["phone"]), ", ".join(LABELS[f] for f in data["formats"]))
        critical.note(conn, to, told, now)
        store.write_audit(conn, now, "bot", "bot_partner_lead", {"lead": rid, "dialog": d["id"], "to": to})
        bot_ask.queue(conn, d, "🤝 " + told, now, kind="lead", ref=int(rid or 0), bell="")     # and in Telegram (switch «staff», on)
    state.pop("co", None)
    state["partner_sent"] = {"token": token, "lead": rid}
    if co.get("name"):
        state["client_name"] = co["name"]
    return [{"text": bot_setup.text(conn, "partner_done"), "menu": True}]
