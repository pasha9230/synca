"""The alert to the responsible manager of an order (the waiting list): who gets it and through what.
A panel user (the owner or a person with a login) gets it in Telegram, in the chat saved for them (the owner: the chat of the failure alerts),
except a point user: through their point («Рабочее место» or its VK), never Telegram (the owner 2026-10-26: the bell with the sound is enough);
somebody who is not in the panel (the robot, a removed user) is answered through VK by the manager of the point of the order, or, when the
point works in the panel (channel «panel», the owner 2026-10-23), on its «Рабочее место» (for the staff a grey record of the journal only);
when there is no way, the owner is told in Telegram that nobody could be written to. An order of the Avito account of a point (the owner
2026-10-26) goes only to that point: its user who answers for it, its VK or its «Рабочее место»; with no way it is left on «Рабочее место», never with
the owner. Every outcome is written in the feed of the order.
In VK the bot signs it «(бот) ». Nothing here is sent to a client."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from . import connections, notify, order_points as points, orders, store, users, vk_send
from .secretbox import SecretBox, SecretKeyError
from .transport import Transport, urllib_transport

OWNER_LOGIN = "owner"                     # the owner's login unless the panel setting names another (panel.__init__: app.config AUTHOR, «owner»)
KIND = "telegram_users"                   # the panel setting of the alerts: {"chats": {login: chat_id}, "owner_login": login}
AUTHOR = "оповещение"
CHAT_ID = re.compile(r"^-?\d{1,20}$")


def user_chats(conn) -> Dict[str, str]:
    chats = connections.get_config(conn, KIND, 0).get("chats")
    return dict(chats) if isinstance(chats, dict) else {}


def set_user_chat(conn, login, chat_id, now: str, author: str) -> None:
    """Save (or, when empty, remove) the Telegram chat of a panel user."""
    login = str(login or "").strip()
    text = str(chat_id or "").strip()
    if not login or len(login) > 60:
        raise orders.OrderError("Логин пользователя: от 1 до 60 знаков.")
    if text and not CHAT_ID.match(text):
        raise orders.OrderError("Чат Telegram: число (у группы со знаком минус).")
    chats = user_chats(conn)
    if text:
        chats[login] = text
    else:
        chats.pop(login, None)
    connections.set_config(conn, KIND, 0, {**connections.get_config(conn, KIND, 0), "chats": chats}, now, author)


def _owner_login_found(conn) -> tuple:
    """(the owner's login of the alerts, whether it is a person found by the role instead of the setting). The panel setting when it names an
    active panel user; else (no setting, or a login nobody has, or a user switched off) the first by login of the active users of the role
    «owner» (the bug of 2026-12-05: «owner» named nobody, the tasks «Взять клиента» went to no one); with no such user, as before: the
    setting, else «owner»."""
    login = connections.get_config(conn, KIND, 0).get("owner_login")
    login = str(login).strip() if isinstance(login, str) and login.strip() else ""
    if login and users.exists(conn, login) and users.is_active(conn, login):
        return login, False
    row = conn.execute("SELECT u.login FROM panel_user u LEFT JOIN panel_user_role r ON r.login = u.login "
                       "WHERE COALESCE(r.role, 'owner') = 'owner' AND COALESCE(r.active, 1) = 1 ORDER BY u.login LIMIT 1").fetchone()
    if row is not None:
        return row[0], True
    return login or OWNER_LOGIN, False


def get_owner_login(conn) -> str:
    """The login the alerts treat as the owner's (the owner's chat is the chat of the failure alerts): _owner_login_found."""
    return _owner_login_found(conn)[0]


def written_owner_login(conn) -> str:
    """The owner's login as it was before 2026-12-05: the panel setting, else «owner» (the shared password's login, panel AUTHOR). The orders
    and the tasks written with it stay the owner's."""
    login = connections.get_config(conn, KIND, 0).get("owner_login")
    return str(login).strip() if isinstance(login, str) and login.strip() else OWNER_LOGIN


def owner_logins(conn) -> set:
    """Every login that is the owner's for the alerts: the person found (get_owner_login) and the written one (written_owner_login, the shared
    password): an order «owner» answers for is still the owner's, its alert in the chat of the failure alerts."""
    return {get_owner_login(conn), written_owner_login(conn)}


def owner_others(conn, logins) -> List[str]:
    """Of `logins`, who gets a Telegram of their own besides the chat of the failure alerts (the owner's notifier): all but the written owner's
    login (that chat itself); the owner found by the role is one of them with a chat of their own, as before 2026-12-05."""
    written = written_owner_login(conn)
    return [x for x in logins if x != written]


def task_login(conn, login: str, main_login: str) -> str:
    """Whose «Мои задачи» a session sees: the shared password (the main login, no panel user) sees the owner's login of the alerts — before
    2026-12-05 they were one login, «owner»."""
    if login and login == main_login and not users.exists(conn, login):
        return get_owner_login(conn)
    return login


def reassign_lost_owner_tasks(conn, now: str) -> int:
    """Once a person answers as the owner (_owner_login_found by the role): the open tasks given to «owner», a login nobody has, go to them
    (2026-12-05: «Взять клиента», «Написать поставщику…» waited for nobody). Only the open ones; the audit keeps which. Idempotent; commits."""
    login = get_owner_login(conn)
    if login == OWNER_LOGIN or users.exists(conn, OWNER_LOGIN):
        return 0
    ids = [r[0] for r in conn.execute("SELECT id FROM callback_task WHERE assignee = ? AND done_at IS NULL AND cancelled_at IS NULL ORDER BY id",
                                      (OWNER_LOGIN,))]
    if not ids:
        return 0
    conn.execute("UPDATE callback_task SET assignee = ? WHERE assignee = ? AND done_at IS NULL AND cancelled_at IS NULL", (login, OWNER_LOGIN))
    store.write_audit(conn, now, "server", "tasks_owner_reassigned", {"from": OWNER_LOGIN, "to": login, "tasks": ids})
    conn.commit()
    return len(ids)


def set_owner_login(conn, login, now: str, author: str) -> None:
    """Save the owner's login for the alerts; empty brings back «owner». Audited: what it was and what it is."""
    login = str(login or "").strip()
    if len(login) > 60:
        raise orders.OrderError("Логин администратора: до 60 знаков.")
    old = written_owner_login(conn)
    config = {k: v for k, v in connections.get_config(conn, KIND, 0).items() if k != "owner_login"}
    connections.set_config(conn, KIND, 0, {**config, "owner_login": login} if login else config, now, author)
    store.write_audit(conn, now, author, "owner_login", {"from": old, "to": login or OWNER_LOGIN})


def _panel_logins(conn, owner_login: str) -> set:
    return {owner_login} | owner_logins(conn) | {u["login"] for u in users.list_users(conn) if u["role"] != "client"}      # a client is not staff


NO_CHAT = "у %s нет чата Telegram"


def _staff_login(way: dict, card: dict) -> str:
    """The panel person the route goes to (with a Telegram chat or without one), else ''."""
    who = card.get("responsible") or ""
    return who if who and (way["channel"] == "telegram" or (way["channel"] == "owner" and way["why"] == NO_CHAT % who)) else ""


def route(conn, card: dict, owner_login: Optional[str] = None) -> dict:
    """{"channel": "telegram"|"vk"|"panel"|"owner", "to": chat, peer or point, "why": the person, the point, or the reason nobody can be
    written to}.
    The owner's login (whose chat is the chat of the failure alerts) is the written one (written_owner_login) unless one is given; the owner
    found by the role is a panel person with a chat of their own, as before 2026-12-05."""
    owner_login = owner_login or written_owner_login(conn)
    who = card["responsible"]                                      # whoever answers for the card (the maker unless another is named)
    own = None if card.get("to_staff") else points.of_account(conn, card.get("id"))   # to_staff: order_manager.staff_card
    if own is not None:                                            # an order of a point's Avito account: only that point (the owner 2026-10-26)
        return dict(_point_route(own), own_point=own["id"])
    mine = _users_point(conn, who)
    if mine is not None:                                           # a point user: through their point, never Telegram (the owner 2026-10-26)
        return _point_route(mine) if mine else {"channel": "owner", "to": "", "why": "точки пользователя «%s» больше нет" % who}
    if who in _panel_logins(conn, owner_login):
        chat = (connections.get_config(conn, "telegram", 0).get("chat_id") if who == owner_login else user_chats(conn).get(who)) or ""
        if chat:
            return {"channel": "telegram", "to": str(chat), "why": who}
        return {"channel": "owner", "to": "", "why": NO_CHAT % who}
    point = card.get("point")
    if not point:
        return {"channel": "owner", "to": "", "why": "ответственный «%s» не в панели, а у заказа нет точки" % who}
    if points.in_panel(point):
        return {"channel": "panel", "to": str(point["id"]), "why": point["name"]}
    if point["channel"] != "vk" or not point["vk_peer_id"]:
        return {"channel": "owner", "to": "", "why": "у точки «%s» не привязан ВК" % point["name"]}
    return {"channel": "vk", "to": str(point["vk_peer_id"]), "why": point["name"]}


def _users_point(conn, who: str) -> Optional[dict]:
    """The point of a point user (role «point»), whose news go through the point only: {} when it is gone (still never Telegram, review of
    lane 3); None for anybody else."""
    role = users.get_role(conn, who) if who and users.exists(conn, who) else None
    if not role or role["role"] != "point":
        return None
    try:
        return points.get_point(conn, role["point_id"]) if role["point_id"] else {}
    except points.PointError:
        return {}


def _point_route(point: dict) -> dict:
    """The way to a point: its «Рабочее место» (the panel) or its VK; never the Telegram of a person of the point, even with a chat saved (the
    owner 2026-10-26, plan answer 8: the bell with the sound is enough). «owner» here only means there is no way (for an order of the point's
    account deliver then leaves it on «Рабочее место», never with the owner)."""
    if points.in_panel(point):
        return {"channel": "panel", "to": str(point["id"]), "why": point["name"]}
    if point["channel"] != "vk" or not point["vk_peer_id"]:
        return {"channel": "owner", "to": "", "why": "у точки «%s» не привязан ВК" % point["name"]}
    return {"channel": "vk", "to": str(point["vk_peer_id"]), "why": point["name"]}


POINT_WORDS = re.compile(r"\b(?:WebMIM|MIM|МИМ)\b")


def for_point(text: str) -> str:
    """An alert as a point reads it (VK, «Рабочее место»): WebMIM is never named to a point (the owner 2026-10-30, lane point-vk-webmim) —
    «номер заказа WebMIM» reads «номер заказа у поставщика». The office's words (the journal, Telegram, the bell) are not changed."""
    return POINT_WORDS.sub("у поставщика", str(text or ""))


def _leave_on_point(conn, way: dict, card: dict, text: str, now: str, failure: str) -> str:
    """An alert of a point's account order that could not go: kept on the point's «Рабочее место» and in the journal; the owner is not told."""
    try:
        points.add_note(conn, way["own_point"], "alert", for_point(text), now, card["id"])
        kept = "оставлено точке на «Рабочем месте»"
    except Exception as err:                                       # a busy base: the red record of the journal is what is left
        conn.rollback()
        kept = "на «Рабочем месте» не записано (%s)" % err.__class__.__name__
    _event(conn, card["id"], now, "Оповещение не отправлено: %s; %s (заказ аккаунта точки: администратору не пишется)" % (failure, kept))
    return "не отправлено: %s; %s" % (failure, kept)


def _event(conn, card_id, now: str, text: str) -> None:
    orders.add_event(conn, card_id, now, AUTHOR, "notify", text)
    conn.commit()


def deliver(conn, box: Optional[SecretBox], card: dict, text: str, now: str, tg_http: Transport = urllib_transport,
            vk_http: Transport = urllib_transport, owner_login: Optional[str] = None, way: Optional[dict] = None) -> str:
    """Write the alert; never raises. Returns «отправлено …» or «не отправлено …» (the owner is told in the second case when possible).
    `way`: where it goes, when not to the responsible (tell_point)."""
    from . import critical
    way = way or route(conn, card, owner_login)
    failure = way["why"] if way["channel"] == "owner" else ""
    if _staff_login(way, card) and not critical.telegram_allowed(False):
        # the owner 2026-11-06: an order's alert is not critical, Telegram gets it no more. The person reads it on their own bell (critical.note:
        # an order of a point's account too, whose records the staff never see); the journal of the order keeps a grey line without the text,
        # as before (the point may read the journal of its order).
        who = _staff_login(way, card)                              # with a Telegram chat or without: the same bell
        key = "bell|%s|%s|%s" % (card["id"], who, text)
        if notify.sent_recently(conn, key, now):                  # a repeat of the same alert (its caller failed after it)
            return "в колокольчике (%s; повтор не записан)" % who
        label = "Заказ №%d: " % card["id"]
        if not critical.note(conn, [who], text if text.startswith(label) else label + text, now):
            failure = "колокольчик → %s: не записано" % who
        else:
            notify.remember_sent(conn, key, now)                   # in the commit of the event: both, or neither
            _event(conn, card["id"], now, "Оповещение в колокольчике: %s (в Telegram только критичное)" % who)
            return "в колокольчике (%s)" % who
        way = {"channel": "owner", "to": "", "why": failure}
    if way["channel"] == "telegram":
        key = "order|%s|%s|%s" % (card["id"], way["to"], text)
        if notify.sent_recently(conn, key, now):                  # a repeat of the same alert (its caller failed after it): Telegram has no key
            _event(conn, card["id"], now, "Оповещение уже отправлено в течение часа: Telegram → %s (повтор не отправлен)" % way["why"])
            return "отправлено в Telegram (%s; повтор не отправлен)" % way["why"]
        try:
            token = connections.get_secret(conn, box, "telegram", 0, "bot_token") if box is not None else ""
            notify.send_message(token, way["to"], text, http=tg_http)
            notify.remember_sent(conn, key, now)                   # in the commit of the event: both, or neither
            _event(conn, card["id"], now, "Оповещение отправлено: Telegram → %s" % way["why"])
            return "отправлено в Telegram (%s)" % way["why"]
        except (notify.NotifyError, SecretKeyError) as err:
            failure = "Telegram → %s: %s" % (way["why"], err)
    elif way["channel"] == "vk":
        try:
            sender = vk_send.sender_for(conn, box, http=vk_http)
            if sender is None:
                raise vk_send.VkError("ВК не настроен: нет ключа сообщества.")
            from .order_manager import signed
            body = signed(for_point(text))                         # the bot writes it: «(бот) » (the owner 2026-10-24); no WebMIM to a point
            message_id = sender(way["to"], body, random_id=vk_send.stable_id("notify|%s|%s|%s|%s" % (card["id"], way["to"], body, now[:13])))
            if way.get("remember"):                                # tell_point's text with the client: its number, to correct it later
                from . import vk_point_fix
                vk_point_fix.remember(conn, card["id"], way["to"], message_id, body.strip(), way["remember"], now)
            _event(conn, card["id"], now, "Оповещение отправлено: ВК → точка «%s»" % way["why"])
            return "отправлено в ВК (%s)" % way["why"]
        except vk_send.VkError as err:
            failure = "ВК → точка «%s»: %s" % (way["why"], err)
    elif way["channel"] == "panel":                                # the point's own «Рабочее место»; the staff get no alert of it (grey)
        try:
            points.add_note(conn, int(way["to"]), "alert", for_point(text), now, card["id"])
            _event(conn, card["id"], now, "Оповещение показано точке «%s» в панели" % way["why"])
            return "показано точке в панели (%s)" % way["why"]
        except Exception as err:                                   # a busy base: the owner is told, as when nobody can be written to
            conn.rollback()
            failure = "панель → точка «%s»: %s" % (way["why"], err.__class__.__name__)
    if way.get("own_point") is not None:
        return _leave_on_point(conn, way, card, text, now, failure)
    from . import order_alerts
    kinds = order_alerts.people_kinds(conn)
    who = order_alerts.responsibles(conn, kinds, card["id"]).get(card["id"], "")      # the order's own, not the card's of tell_point
    if kinds.get(who) == "staff" and points.of_account(conn, card["id"]) is None:
        # the owner 2026-11-03: a failure of an order is its responsible's only (the red record); not of a point's account order: the staff
        # never see its records (order_alerts._quiet), so the owner is told as before (review 1)
        _event(conn, card["id"], now, "Оповещение не отправлено: %s; ответственному (%s) — в «Уведомлениях»" % (failure, who))
        return "не отправлено: %s; ответственному — в «Уведомлениях»" % failure
    told = ""
    if not critical.telegram_allowed(False):                       # a failed alert is no critical news: the red record, the journal and
        # the owners' own bell when nobody of the staff can see the order's records (a point's account order, order_alerts._quiet)
        told = ""
        if points.of_account(conn, card["id"]) is not None and critical.note(
                conn, order_alerts.owner_people(conn), "Некому отправить оповещение по заказу №%d (%s).\n%s" % (card["id"], failure, text), now):
            told = "; администраторам — в колокольчике"
        _event(conn, card["id"], now, "Оповещение не отправлено: %s%s; в Telegram не пишется (туда только критичное)" % (failure, told))
        return "не отправлено: %s%s" % (failure, told)
    key = "owner|%s|%s|%s" % (card["id"], failure, text)
    try:
        owner = notify.notifier_for(conn, box, http=tg_http)
        if owner is not None and notify.sent_recently(conn, key, now):
            told = "; администратору уже написано в Telegram (повтор не отправлен)"
        elif owner is not None:
            owner("Некому отправить оповещение по заказу №%d (%s).\n%s" % (card["id"], failure, text))
            notify.remember_sent(conn, key, now)                   # in the commit of the event below
            told = "; администратору написано в Telegram"
    except (notify.NotifyError, SecretKeyError):
        told = "; администратору написать не удалось"
    others = owner_others(conn, order_alerts.owner_people(conn)) if not who else []
    if others:                                     # nobody answers for it: both owners (the owner 2026-11-03)
        how = tell_people(conn, box, others, "Некому отправить оповещение по заказу №%d (%s).\n%s" % (card["id"], failure, text),
                          tg_http=tg_http, now=now)
        told += "" if how.startswith("Telegram: ни у кого нет чата") else "; " + how      # a second owner without Telegram is no news
    _event(conn, card["id"], now, "Оповещение не отправлено: %s%s" % (failure, told))
    return "не отправлено: %s%s" % (failure, told)


def tell_point(conn, box: Optional[SecretBox], card: dict, text: str, now: str, tg_http: Transport = urllib_transport,
               vk_http: Transport = urllib_transport, remember: str = "") -> str:
    """Write to the point of the order itself (its «Рабочее место» or its VK, as deliver writes a point), not to the responsible; never raises.
    No way to the point: the owner is told, as by deliver. `remember`: the kind of the text (vk_point_fix) whose number in VK is kept."""
    point = card.get("point")
    way = _point_route(point) if point else {"channel": "owner", "to": "", "why": "у заказа нет точки"}
    if remember and way["channel"] == "vk":
        way = dict(way, remember=remember)
    own = points.of_account(conn, card["id"]) if point else None
    if own is not None:                                            # an order of the point's account: left on its «Рабочее место», never the owner
        way = dict(way, own_point=own["id"])
    return deliver(conn, box, card, text, now, tg_http=tg_http, vk_http=vk_http, way=way)


def missing_order_people(conn) -> List[str]:
    """Who is told of a number a point wrote that the panel does not know (the owner 2026-10-24: the partner adds such orders): every active
    partner; with no active partner (the panel has no roles yet) every active owner and the owner's login of the alerts, so that it is never lost."""
    people = [u for u in users.list_users(conn) if u["active"]]
    partners = sorted(u["login"] for u in people if u["role"] == "partner")
    if partners:
        return partners
    return sorted({u["login"] for u in people if u["role"] == "owner"} | owner_logins(conn))


def tell_people(conn, box: Optional[SecretBox], logins: List[str], text: str, tg_http: Transport = urllib_transport, now: str = "",
                skip_logins=(), critical: bool = False, kind: str = "") -> str:
    """The same text in Telegram to each of these panel users who has a chat (the owner's login: the chat of the failure alerts), once per chat.
    With `now`, the same text to the same chat within the hour is a repeat and is not sent again. Never raises; returns how it went.
    Not `critical` (critical.py): while only the critical news go to Telegram, the same text is a row of each person's own bell (critical.note;
    never a client nor a point user); with `now`, the same text to the same people within the hour is not written again.
    `kind`: a news of telegram_news (a handed client, a new B2B order) — Telegram always (its caller checks its own switch)."""
    from . import critical as crit
    if not (kind or crit.telegram_allowed(critical)):
        return _to_bells(conn, logins, text, now, skip_logins)
    owner = written_owner_login(conn)                                       # the chat of the failure alerts; the owner found by the role: their own
    owner_chat = str(connections.get_config(conn, "telegram", 0).get("chat_id") or "")
    mine = user_chats(conn)
    clients = {u["login"] for u in users.list_users(conn) if u["role"] == "client"}          # a client is not staff: never its chat
    chats: Dict[str, List[str]] = {}
    for login in logins:
        if login in skip_logins:                                            # the person who pressed it themselves
            continue
        chat = owner_chat if login == owner else ("" if login in clients else str(mine.get(login) or ""))
        if chat:
            chats.setdefault(chat, []).append(login)
    if not chats:
        return "Telegram: ни у кого нет чата (%s)" % ", ".join(logins)
    try:
        token = connections.get_secret(conn, box, "telegram", 0, "bot_token") if box is not None else ""
    except SecretKeyError as err:
        return "Telegram не отправлен: %s" % err
    sent, failed = [], []
    for chat, who in sorted(chats.items()):
        key = "people|%s|%s" % (chat, text)
        if now and notify.sent_recently(conn, key, now):                  # the same news to the same chat within the hour: a repeat, not sent
            sent += who
            continue
        try:
            notify.send_message(token, chat, text, http=tg_http)
            if now:
                notify.remember_sent(conn, key, now)
                conn.commit()                                      # kept even when the caller's own record of it fails afterwards
            sent += who
        except notify.NotifyError as err:
            failed.append("%s: %s" % (", ".join(who), err))
    parts = ["Telegram: отправлено (%s)" % ", ".join(sent)] if sent else []
    if failed:
        parts.append("Telegram не отправлен (%s)" % "; ".join(failed))
    return "; ".join(parts)


def _to_bells(conn, logins, text: str, now: str, skip_logins=()) -> str:
    """tell_people while Telegram takes only the critical: the person's own bell instead. Never raises."""
    from . import critical
    try:
        roles = {u["login"]: u["role"] for u in users.list_users(conn)}
        owner = owner_logins(conn)
        people = sorted({x for x in logins if x and x not in skip_logins and (x in owner or roles.get(x) not in ("client", "point", None))})
        if not people:
            return "Telegram: не отправляется, туда только критичное; в колокольчик некому (%s)" % ", ".join(logins)
        key = "bells|%s|%s" % (",".join(people), text)
        if now and notify.sent_recently(conn, key, now):
            return "Telegram: не отправляется, туда только критичное; в колокольчике (%s; повтор не записан)" % ", ".join(people)
        if not critical.note(conn, people, text, now or store.moscow_iso()):
            return "Telegram: не отправляется, туда только критичное; колокольчик не записан (%s)" % ", ".join(people)
        if now:
            notify.remember_sent(conn, key, now)
            conn.commit()
        return "Telegram: не отправляется, туда только критичное; в колокольчике (%s)" % ", ".join(people)
    except Exception as err:                                       # noqa: BLE001 - never raises, as tell_people
        try:
            conn.rollback()
        except Exception:                                          # noqa: BLE001
            pass
        return "Telegram: не отправляется, туда только критичное; колокольчик не записан (%s)" % type(err).__name__


class _NotSent(Exception):
    pass


UNSEEN_MINUTES = 15
UNSEEN_START_KEY = "point_unseen_start"           # app_state: the notes written before the safety net came are the past


def escalate_unseen(conn, box: Optional[SecretBox], now: str, tg_http: Transport = urllib_transport) -> int:
    """The safety net of a point in the panel (the lead 2026-10-23, as the old «no VK → the owner»): an alert on its «Рабочее место» that nobody of
    the point opened within 15 minutes of working time (the hours of the handoffs) goes to the owner in Telegram, once. Opened: its «Рабочее место»
    or, since the alert, the order's card (lane 3: the owner is never told what the point already saw). Returns how many."""
    from datetime import datetime
    from . import order_manager
    start = store.get_state(conn, UNSEEN_START_KEY)
    if not start:
        store.set_state(conn, UNSEEN_START_KEY, now)
        return 0
    hours = order_manager.duty_settings(conn)["hours"]
    moment = datetime.fromisoformat(now[:19])
    passed = 0
    for point in points.list_points(conn):
        if not points.in_panel(point):
            continue
        for note in points.unseen_alerts(conn, point["id"], start):
            if order_manager.take_deadline(note["at"], hours, UNSEEN_MINUTES) > moment:
                continue
            if points.of_account(conn, note.get("order_id")) is not None:     # an order of a point's account: the point's only (2026-10-26)
                points.mark_escalated(conn, note["id"], now, "заказ аккаунта точки: администратору не передаётся")
                continue
            if points.opened_order(conn, point["id"], note.get("order_id"), note.get("at")):   # the point opened the order: it is seen
                points.mark_escalated(conn, note["id"], now, "точка открыла заказ: администратору не передаётся")
                continue
            text = "Точка «%s» не открыла оповещение%s за %d минут рабочего времени.\n%s" % (
                point["name"], " по заказу №%d" % note["order_id"] if note.get("order_id") else "", UNSEEN_MINUTES, note.get("text") or "")
            key = "unseen|%s" % note["id"]
            try:
                from . import critical, order_alerts
                if not critical.telegram_allowed(False):           # not critical: the owners' own bell, the record of the order below
                    told = notify.sent_recently(conn, "bell-" + key, now) or critical.note(conn, order_alerts.owner_people(conn), text, now)
                    if told:
                        notify.remember_sent(conn, "bell-" + key, now)     # the mark below failed (a busy base): not written twice
                        conn.commit()
                    raise _NotSent("в колокольчике (в Telegram только критичное)" if told else "колокольчик не записан")
                owner = notify.notifier_for(conn, box, http=tg_http)
                if owner is None:
                    raise notify.NotifyError("Telegram не настроен")
                if not notify.sent_recently(conn, key, now):       # sent, but the mark below failed (a busy base): not sent twice
                    owner(text)
                    notify.remember_sent(conn, key, now)
                    conn.commit()                                  # kept even when the mark below fails
                outcome = "администратору написано в Telegram"
            except _NotSent as err:
                outcome = "администратору: %s" % err
            except (notify.NotifyError, SecretKeyError) as err:
                outcome = "администратору написать не удалось: %s" % err
            if not points.mark_escalated(conn, note["id"], now, outcome):
                continue
            passed += 1
            if note.get("order_id") and conn.execute("SELECT 1 FROM order_card WHERE id = ?", (note["order_id"],)).fetchone():
                orders.add_event(conn, note["order_id"], now, AUTHOR, "notify", "Точка «%s» не открыла оповещение за %d минут: %s." % (
                    point["name"], UNSEEN_MINUTES, outcome), level="yellow")
                conn.commit()
    return passed
