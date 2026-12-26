"""How big a request may be. The panel takes 2 MB (MAX_CONTENT_LENGTH); a page that takes a bigger file is a row of ROOMY with its own
limit. The limit is raised for a signed-in person only and before the form is read: check_csrf reads it before the page's own code runs,
so register() puts the hook in front of every other one. The addresses of machines (/api/…, a key in the header, no form for check_csrf)
raise their own limits after the key is checked (routes_agent, routes_market, routes_site).

nginx has a limit of its own in front of the panel (deploy/nginx-panel.conf, 1 MB for the rest): a new row here needs its location there
(tests/test_body_limits.py holds them together)."""
from __future__ import annotations

import re

from flask import request, session

from .. import chats, finance_ledger, km_files, messenger, supplier_sale, team_chat
from .routes_finance_file import BODY_MAX as TABLE_BODY_MAX
from .routes_finance import ROLES as LEDGER_ROLES

DEFAULT = 2 * 1024 * 1024                    # uploads are tables of a few hundred rows
FORM = 512 * 1024                            # the other fields of a form that carries a file

# (the address, the biggest body, whose: None — anybody signed in; the page's own right is checked after)
ROOMY = tuple((re.compile(pattern), limit, roles) for pattern, limit, roles in (
    (r"/driver/expense", finance_ledger.BODY_MAX, None),                                    # the photo of a receipt
    (r"/finance/ledger", finance_ledger.BODY_MAX, LEDGER_ROLES),
    (r"/finance/file/.+", TABLE_BODY_MAX, None),                                            # the table and its rows sent back with the page
    (r"/finance/split/import(/.*)?", TABLE_BODY_MAX, None),
    (r"/team/\d+/send", team_chat.FILE_MAX + FORM, None),
    (r"/(chats/m/\d+|my-point/messenger|shop/messenger)/send", messenger.FILE_MAX + FORM, None),
    (r"/chats/\d+/send(-image)?", chats.MAX_IMAGE_BYTES + FORM, None),                      # a photo to Avito (the browser makes it smaller first)
    (r"/orders/km/(answer|edited)", km_files.FILE_MAX + FORM, None),
    (r"/prices/(bulk|sale)/(preview|apply)", supplier_sale.FILE_MAX + FORM, None),          # the list as a file, then as the text of the form
))


def limit_for(path: str):
    """(the limit, whose) of a page that takes more than the panel's usual; (None, None) for the rest."""
    for pattern, limit, roles in ROOMY:
        if pattern.fullmatch(path):
            return limit, roles
    return None, None


def raise_limit() -> None:
    if request.method != "POST" or not session.get("user"):              # never for a stranger
        return
    limit, roles = limit_for(request.path)
    if limit is None:
        return
    if roles is not None:
        from .common import current_user
        if current_user()["role"] not in roles:
            return
    request.max_content_length = limit
    request.max_form_memory_size = limit


def register(app) -> None:
    app.before_request_funcs.setdefault(None, []).insert(0, raise_limit)
