"""After an action the page stays where it was (the owner 2026-12-25: «страница не прыгает при кнопках и фильтрах»; the case: «Удалить» in
the card of a B2B client opened from «Пользователи → Клиенты B2B» went to «Пользователи» without the tab — «такие же действия могут быть
в других разделах … исключи подобное!»).

One rule for every form of the panel (~780 redirects after a POST), in after_request, instead of each route minding it:
- a form sent (POST, not a script's fetch) is answered with a redirect to a page of the panel;
- the redirect names the page but not the view it was opened with (the tab, the filters, the search, the page of the list): the view is
  taken from the page the person came from — the Referer when the form stood on that very page, else the last view of that page opened in
  this session (the list a card was opened from: «Удалить» in the card goes back to «Пользователи → Клиенты B2B», the card itself is gone);
- only the keys of a view (VIEW_KEYS) come back, never the one-off ones (an open editor «?edit=», a preview, a step, a chosen order,
  a confirmation): a saved row is not opened again, a deleted object is not asked for again;
- what the route chose itself wins: a key it put in the address keeps its value; a key it set to another value (another tab) means
  another view — then nothing is added at all;
- the place on the page (the scroll) comes back by app.js (13d), an anchor «#…» of a tab by app.js (13g): the browser never sends it.
Script requests (X-Requested-With: fetch), a form with its own way back that carries the view (_own_back: «next»/«back» with a query,
or a word the route reads), other hosts, «Вход»/«Выход» are never touched."""
from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit

from flask import request, session

from . import page_prefs

# the keys of a view: tabs, filters, search, sort, the page of a list (the GET forms of the templates and page_prefs.PAGES)
VIEW_KEYS = frozenset("""
a acc account asrc b brand by c car_make car_model car_variant car_year category ch closed cmp col commercial cs d day
days debt df dir dk dt due f flt from g h hp hs k kind km l level m manager mine missed mixed mk n nm o only ord ost p page pay period
period_from period_to pf pg point points pt q qty_from qty_to r r_from r_to rev rf role s season show size sn sort src st status studs sup t
tab tag to type upto v view w wh who xb xf
""".split()) | frozenset(k for keys, _, _ in page_prefs.PAGES.values() for k in keys.split())
TRAIL = "stay"              # session: {path: query} — the last view (VIEW_KEYS only) of the pages opened lately
TRAIL_MAX = 12
TRAIL_BYTES = 1500          # the whole trail at most: the session cookie stays far below 4 KB (the oldest pages go first)
VALUE_MAX = 300
SKIP_PATHS = ("/login", "/logout", "/static/")
OWN_BACK = ("next", "back", "return_to")     # the form's own way back (_own_back): with its view in it — the route's own way, untouched


def _view(query: str) -> list:
    """The view keys of a query string, in their order: [(key, value)]."""
    return [(k, v[:VALUE_MAX]) for k, v in parse_qsl(query, keep_blank_values=False) if k in VIEW_KEYS][:60]


def _ours(parts) -> bool:
    return not parts.netloc or parts.netloc == request.host


def remember(response):
    """after_request, a page opened (GET, HTML): its view is the one a later action on another page comes back to."""
    if request.method != "GET" or response.status_code != 200 or not session.get("user") \
            or request.headers.get("X-Requested-With") == "fetch" or not (response.mimetype or "").startswith("text/html") \
            or request.path.startswith(SKIP_PATHS):
        return response
    trail = session.get(TRAIL)
    trail = dict(trail) if isinstance(trail, dict) else {}
    view = urlencode(_view(request.query_string.decode("utf-8", "replace")))
    if trail.get(request.path) == (view or None):
        return response
    trail.pop(request.path, None)
    if view:
        trail[request.path] = view
        while trail and (len(trail) > TRAIL_MAX or sum(len(k) + len(v) for k, v in trail.items()) > TRAIL_BYTES):
            trail.pop(next(iter(trail)))
    if trail or TRAIL in session:
        session[TRAIL] = trail
    return response


def came_from(path: str) -> str:
    """The query of the view the person left the page `path` with: the Referer of the same page, else the last view of it (or "")."""
    ref = urlsplit(request.headers.get("Referer", ""))
    if ref.netloc and not _ours(ref):                     # sent from another site: nothing of any view
        return ""
    if ref.path == path:
        return ref.query
    trail = session.get(TRAIL)
    return trail.get(path, "") if isinstance(trail, dict) else ""


def with_view(location: str) -> str:
    """The address of a redirect with the view of the page the person came from (see the module), or the address itself."""
    parts = urlsplit(location)
    if not _ours(parts) or not parts.path.startswith("/") or parts.path.startswith("//") or parts.path.startswith(SKIP_PATHS):
        return location
    back = _view(came_from(parts.path))
    if not back:
        return location
    own = parse_qsl(parts.query, keep_blank_values=True)
    mine = {}
    for k, v in own:
        mine.setdefault(k, []).append(v)
    theirs = {}
    for k, v in back:
        theirs.setdefault(k, []).append(v)
    if any(k in theirs and theirs[k] != vs for k, vs in mine.items()):      # the route chose another view (another tab): its own
        return location
    added = [(k, v) for k, v in back if k not in mine]
    if not added:
        return location
    query = urlencode(own + added)
    out = parts.path + "?" + query + ("#" + parts.fragment if parts.fragment else "")
    return (parts.scheme + "://" + parts.netloc + out) if parts.netloc else out


def _own_back() -> bool:
    """The form says itself where to go back with the view: a «next»/«back» with its own query (the page put its tab and filters there),
    or not a plain address of ours («duplicates», another site — the route checks it). A bare address of a page («/alerts», «/b2b/c/x#limit»)
    names only the page: the view is added as for any redirect."""
    for key in OWN_BACK:
        value = str(request.form.get(key) or "")
        if value and (not value.startswith("/") or value.startswith("//") or "\\" in value or "?" in value):
            return True
    return False


def after_post(response):
    """after_request: a form's redirect keeps the view (the module)."""
    if request.method != "POST" or response.status_code not in (301, 302, 303) or not session.get("user") \
            or request.headers.get("X-Requested-With") == "fetch" or _own_back():
        return response
    location = response.headers.get("Location", "")
    if location:
        new = with_view(location)
        if new != location:
            response.headers["Location"] = new
    return response
