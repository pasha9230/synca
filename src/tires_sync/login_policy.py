"""«Настройки → Безопасность и входы»: how long a sign-in lives without an action and the limits of wrong passwords (the owner 2026-12-26).

- One row of app_state (KEY, JSON); a number missing or broken there is the default. Every change is a row of the journal («login_policy»:
  who, when, было → стало); the page shows the last ones from there.
- «days»: a session without an action of the person this long is over (common.session_valid; the polls of an open tab are no action).
- The limits of wrong passwords in the last `minutes`: `pair` — one address and one login, `address` — one address, every login together,
  `login` — one login from every address. Over it an address has ONE try (common.login_blocked): the right password signs in at once,
  so a stranger never locks the person out, and a guesser gets one password per address. A device the login was signed in from
  (DEVICE_DAYS, a signed cookie) and an address it was signed in from lately (KNOWN_DAYS) keep the tries of `pair`.
- The cookie of the session lives GRACE_DAYS longer than the term: the server ends the session itself and can say why."""
from __future__ import annotations

import json
from typing import Dict, List

from . import store

KEY = "login_policy"
KNOWN_DAYS = 30               # an address a login was signed in from this lately is its own one
DEVICE_DAYS = 180             # the cookie «this device signed in with this login»: signed, gives no sign-in
GRACE_DAYS = 30
OVER = "Вход завершён. Войдите снова — и повторите действие."       # a button pressed on a page whose sign-in is no more
# key: (the default, the least, the most, the title in the journal and in a refusal)
FIELDS = {
    "days": (7, 1, 90, "Вход открыт без действий, дней"),
    "pair": (5, 3, 50, "Ошибок с одного адреса к одному логину"),
    "login": (10, 3, 200, "Ошибок к одному логину со всех адресов"),
    "address": (20, 3, 500, "Ошибок с одного адреса ко всем логинам"),
    "minutes": (15, 1, 720, "Ждать после ошибок, минут"),            # below a day: the failures are kept a day (store.add_login_failure)
}
GROUPS = {"idle": ("days",), "limits": ("pair", "login", "address", "minutes")}     # the two forms of the page


class PolicyError(ValueError):
    """A refusal; the text is for the person."""


def defaults(config=None) -> Dict[str, int]:
    """The defaults of the code; MAX_LOGIN_FAILURES and LOGIN_WINDOW_SECONDS of the panel's config stand over them."""
    out = {key: spec[0] for key, spec in FIELDS.items()}
    if config is not None:
        out["pair"] = int(config.get("MAX_LOGIN_FAILURES") or out["pair"])
        out["minutes"] = max(int(config.get("LOGIN_WINDOW_SECONDS") or out["minutes"] * 60) // 60, 1)
    return out


def get(conn, config=None) -> Dict[str, int]:
    out = defaults(config)
    try:
        saved = json.loads(store.get_state(conn, KEY) or "{}")
    except ValueError:
        saved = {}
    for key, (_default, least, most, _title) in FIELDS.items():
        value = saved.get(key) if isinstance(saved, dict) else None
        if isinstance(value, int) and not isinstance(value, bool) and least <= value <= most:
            out[key] = value
    return out


def save(conn, group: str, form, now: str, author: str, config=None) -> List[dict]:
    """One form of the page; returns what changed: [{key, from, to}] (empty: nothing). Commits."""
    if group not in GROUPS:
        raise PolicyError("Неизвестная настройка.")
    was = get(conn, config)
    new = dict(was)
    for key in GROUPS[group]:
        _default, least, most, title = FIELDS[key]
        text = str(form.get(key) or "").strip()
        if not (text.isascii() and text.isdigit() and len(text) <= 4 and least <= int(text) <= most):
            raise PolicyError("%s: укажите целое число от %d до %d." % (title, least, most))
        new[key] = int(text)
    if group == "limits" and new["pair"] > min(new["login"], new["address"]):
        raise PolicyError("Ошибок с одного адреса к одному логину не может быть больше, чем в двух общих порогах.")
    changes = [{"key": key, "from": was[key], "to": new[key]} for key in GROUPS[group] if new[key] != was[key]]
    if changes:
        store.set_state(conn, KEY, json.dumps(new))
        store.write_audit(conn, now, author, "login_policy", {"changes": changes})
    return changes


def told(detail: dict) -> str:
    """The words of a change: «Вход открыт без действий, дней: 7 → 14»."""
    return "; ".join("%s: %s → %s" % (FIELDS[c["key"]][3], c.get("from"), c.get("to"))
                     for c in detail.get("changes") or [] if isinstance(c, dict) and c.get("key") in FIELDS)


def history(conn, limit: int = 5) -> List[dict]:
    """The last changes from the journal, newest first: [{at, author, text}]."""
    rows = conn.execute("SELECT at, author, detail FROM audit WHERE action = 'login_policy' ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"at": r[0], "author": r[1], "text": told(json.loads(r[2] or "{}"))} for r in rows]


def refusal_text(minutes: int) -> str:
    """The one answer of the sign-in page to every refusal over a limit: which limit it was is not said."""
    one, few = minutes % 10 == 1 and minutes % 100 != 11, minutes % 10 in (2, 3, 4) and minutes % 100 not in (12, 13, 14)
    return "Слишком много попыток. Подождите %d %s или войдите с устройства, с которого уже входили." % (
        minutes, "минуту" if one else "минуты" if few else "минут")


def idle_text(days: int) -> str:
    """What the sign-in page says to a person whose session was over by itself."""
    one, few = days % 10 == 1 and days % 100 != 11, days % 10 in (2, 3, 4) and days % 100 not in (12, 13, 14)
    return "Вход завершён: %s %d %s без действий. Войдите снова." % ("прошёл" if one else "прошло", days, "день" if one else "дня" if few else "дней")
