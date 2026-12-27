"""The reply of a chat that was not sent. Its text stays in the browser (localStorage, app.js 13f): three long texts did not fit into the
cookie of the session, and the browser dropped them all. The session keeps only which chats have such a text: the panel alone knows whether
a message went, so a text that did go never comes back for a second press."""
from __future__ import annotations

from flask import session

KEY = "chat_unsent"
MAX = 30                                             # chats with an unsent text at once: the oldest is forgotten


def _set(ids) -> None:
    if ids:
        session[KEY] = ids[-MAX:]
    else:
        session.pop(KEY, None)


def _others(chat_row: int) -> list:
    return [i for i in session.get(KEY) or [] if i != chat_row]


def keep(chat_row: int) -> None:
    """The message was refused: the browser puts its text back into the field."""
    session.pop("draft_%d" % chat_row, None)
    _set(_others(chat_row) + [chat_row])


def forget(chat_row: int) -> None:
    """It went, or may have gone."""
    session.pop("draft_%d" % chat_row, None)
    if chat_row in (session.get(KEY) or []):
        _set(_others(chat_row))


def of_chat(chat_row: int) -> dict:
    """{unsent, draft} for _chat_composer.html. `draft`: the text an old cookie still holds, given once (the browser keeps it from then on)."""
    old = session.get("draft_%d" % chat_row)
    if old:
        keep(chat_row)
    return {"unsent": chat_row in (session.get(KEY) or []), "draft": old or ""}
