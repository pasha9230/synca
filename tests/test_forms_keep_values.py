"""Every form of the panel: «сохранил → перезагрузил → на месте» (the owner 2026-12-25: «чтобы все разделы и все панели работали
корректно, без нареканий»; the case: «Каналы продаж → Сайт» kept neither «Лето» nor its own brands).

The base of tests/test_all_pages_no_500.py (data of every kind), every page of a role, every POST form on it. A form is sent the way a
browser sends it on Enter: every field as rendered, ONE field changed, the first submit button of the form. Then the page is opened again.

1. No form answers «Ошибка на сервере» (500) or raises, for any role, whatever one field holds.
2. Enter presses the form's main button: a form with typed fields whose first submit button is a named second action (as «Добавить
   правило» was in «Настройки»: Enter there lost the whole save) is listed in ENTER_OK with the reason, or fixed (a hidden nameless first
   button, see _order_window.html).
3. KEEP: the settings proven to be kept stay kept — after the save the reopened page shows the new value.

Each try starts from the same base (sqlite backup): one form's save never changes what the next one sees.
To refresh KEEP after a deliberate change: FORMS_RECORD=1 pytest tests/test_forms_keep_values.py -k keep -s (prints the kept pairs)."""
from __future__ import annotations

import os
import re
import sqlite3
import traceback
from html.parser import HTMLParser

import pytest
from werkzeug.datastructures import MultiDict

from test_all_pages_no_500 import addresses, client_of, no_network, world  # noqa: F401  (fixtures)

SKIP_ACTIONS = ("/logout", "/login", "http")
SKIP_NAMES = {"csrf", "next", "back", "q", "tab", "return_to", "was", "seen", "plan", "sign", "expected"}
TRIES = int(os.environ.get("FORMS_TRIES", "2"))           # changed fields per form (the first ones that can change)


# --------------------------------------------------------------------------------------------------------------------------------------
# the forms of a page
# --------------------------------------------------------------------------------------------------------------------------------------

class _Forms(HTMLParser):
    """Forms with their fields and submit buttons in tree order; a field with form="id" belongs to that form wherever it stands."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms, self.by_id, self.cur, self.later = [], {}, None, []
        self.select = self.textarea = self.button = self.option = None

    def _owner(self, a):
        if a.get("form"):
            return self.by_id.get(a["form"]) or a["form"]          # a form defined later: attached at the end
        return self.cur

    def _add(self, owner, kind, item):
        if isinstance(owner, str):
            self.later.append((owner, kind, item))
        elif owner is not None:
            owner[kind].append(item)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.cur = {"method": (a.get("method") or "get").lower(), "action": a.get("action") or "", "id": a.get("id") or "",
                        "fields": [], "buttons": []}
            self.forms.append(self.cur)
            if self.cur["id"]:
                self.by_id[self.cur["id"]] = self.cur
            return
        if tag not in ("input", "select", "option", "textarea", "button"):
            return
        kind = (a.get("type") or ("submit" if tag == "button" else "text")).lower()
        if tag in ("button", "input") and kind == "submit":
            btn = {"name": a.get("name") or "", "value": a.get("value", ""), "formaction": a.get("formaction") or "",
                   "disabled": "disabled" in a, "label": a.get("value", "") if tag == "input" else ""}
            self._add(self._owner(a), "buttons", btn)
            if tag == "button":
                self.button = btn
            return
        if tag == "input":
            if not a.get("name") or kind in ("button", "image", "reset", "file"):
                return
            self._add(self._owner(a), "fields", {"tag": "input", "type": kind, "name": a["name"],
                                                  "value": a.get("value", "on" if kind == "checkbox" else ""), "checked": "checked" in a,
                                                  "disabled": "disabled" in a, "readonly": "readonly" in a,
                                                  "numeric": a.get("inputmode") in ("numeric", "decimal") or kind == "number"})
        elif tag == "select" and a.get("name"):
            self.select = {"tag": "select", "name": a["name"], "options": [], "value": None, "disabled": "disabled" in a,
                           "multiple": "multiple" in a, "readonly": False}
            self._add(self._owner(a), "fields", self.select)
        elif tag == "option" and self.select is not None:
            self.select["options"].append(a.get("value", ""))
            self.option = None if "value" in a else len(self.select["options"]) - 1     # no value: the browser sends the text
            if "selected" in a and self.select["value"] is None:
                self.select["value"] = len(self.select["options"]) - 1        # an index until the text is known
        elif tag == "textarea" and a.get("name"):
            self.textarea = {"tag": "textarea", "name": a["name"], "value": "", "disabled": "disabled" in a, "readonly": "readonly" in a}
            self._add(self._owner(a), "fields", self.textarea)

    def handle_data(self, data):
        if self.textarea is not None:
            self.textarea["value"] += data
        if self.button is not None:
            self.button["label"] += data.strip() + " "
        if self.option is not None and self.select is not None:
            self.select["options"][self.option] += data.strip()

    def handle_endtag(self, tag):
        if tag == "form":
            self.cur = None
        elif tag == "option":
            self.option = None
        elif tag == "select":
            if self.select is not None:
                chosen = self.select["value"]
                self.select["value"] = (self.select["options"][chosen] if isinstance(chosen, int)
                                        else self.select["options"][0] if self.select["options"] else None)
            self.select = self.option = None
        elif tag == "textarea":
            if self.textarea is not None and self.textarea["value"].startswith("\n"):
                self.textarea["value"] = self.textarea["value"][1:]       # the HTML parser keeps the newline a browser drops
            self.textarea = None
        elif tag == "button":
            self.button = None

    def close(self):
        super().close()
        for form_id, kind, item in self.later:
            if form_id in self.by_id:
                self.by_id[form_id][kind].append(item)


def forms_of(html: str) -> list:
    parser = _Forms()
    parser.feed(html)
    parser.close()
    return [f for f in parser.forms if f["method"] == "post"]


def enter_button(form):
    """What Enter presses: the first submit button of the form (a disabled one: none)."""
    first = (form["buttons"] or [None])[0]
    return None if first is None or first["disabled"] else first


def payload(form, fields):
    data = []
    first = enter_button(form)
    if first and first["name"]:
        data.append((first["name"], first["value"]))
    for f in fields:
        if f.get("disabled"):
            continue
        if f["tag"] == "input" and f["type"] in ("checkbox", "radio"):
            if f["checked"]:
                data.append((f["name"], f["value"]))
        elif f["tag"] == "select":
            if f["value"] is not None:
                data.append((f["name"], f["value"]))
        else:
            data.append((f["name"], f["value"]))
    return MultiDict(data)


def target(form, url):
    first = enter_button(form)
    return (first and first["formaction"]) or form["action"] or url


def bump(v: str) -> str:
    v = (v or "").strip()
    if re.fullmatch(r"-?\d+", v):
        return str(int(v) + 3)
    if re.fullmatch(r"-?\d+[.,]\d+", v):
        return str(round(float(v.replace(",", ".")) + 3, 2))
    if re.fullmatch(r"\d\d:\d\d", v):
        return "%02d:%s" % ((int(v[:2]) + 1) % 24, v[3:])
    if re.fullmatch(r"\d{4}-\d\d-\d\d", v):
        return "2026-12-20" if v != "2026-12-20" else "2026-12-21"
    return v + "Тест7"


def changes(fields):
    """[(index, new value or "toggle")] of the fields a person can change."""
    out = []
    for i, f in enumerate(fields):
        if f.get("disabled") or f.get("readonly") or f["name"] in SKIP_NAMES:
            continue
        if f["tag"] == "input":
            if f["type"] == "hidden" or f["type"] == "radio":
                continue
            if f["type"] == "checkbox":
                out.append((i, "toggle"))
            elif f["type"] == "email":
                out.append((i, "test7@example.com"))
            elif f["type"] == "url":
                out.append((i, "https://example.com/test7"))
            elif f["type"] == "tel":
                out.append((i, "+7 900 777-77-77"))
            elif f.get("numeric") and not (f["value"] or "").strip():
                out.append((i, "7"))                                  # an empty number field: a number, not a word the panel refuses
            else:
                out.append((i, bump(f["value"])))
        elif f["tag"] == "textarea":
            out.append((i, (f["value"] or "") + "Тест7"))
        elif f["tag"] == "select" and not f.get("multiple"):
            other = [o for o in f["options"] if o != f["value"]]
            if other:
                out.append((i, other[-1]))
    return out


def changed(fields, idx, new):
    fields = [dict(f) for f in fields]
    if new == "toggle":
        fields[idx]["checked"] = not fields[idx]["checked"]
    else:
        fields[idx]["value"] = new
    return fields


def same(a, b) -> bool:
    a, b = (a or "").strip(), (b or "").strip()
    if a == b:
        return True
    try:
        return abs(float(a.replace(",", ".").replace(" ", "")) - float(b.replace(",", ".").replace(" ", ""))) < 1e-6
    except ValueError:
        digits = re.sub(r"\D", "", a)
        return len(digits) >= 10 and digits[-10:] == re.sub(r"\D", "", b)[-10:]


def key_of(action: str) -> str:
    return re.sub(r"(?<=[/-])\d+(?=/|$)", "N", action.split("?")[0].split("#")[0])


# --------------------------------------------------------------------------------------------------------------------------------------
# the crawl
# --------------------------------------------------------------------------------------------------------------------------------------

def follow(client, r):
    hops = 0
    while r.status_code in (301, 302, 303) and hops < 3:
        where = r.headers.get("Location", "")
        where = where[len("http://localhost"):] if where.startswith("http://localhost") else where
        if not where.startswith("/") or where.startswith("//") or where.startswith(("/login", "/logout")):
            break
        r, hops = client.get(where.split("#")[0]), hops + 1
    return r


_CRAWLED = {}


def page_forms(app, role, ids):
    """{(action key, field names): (page url, form)} — one of each form of the role's pages (crawled once per role and base)."""
    if (app.config["DB_PATH"], role) in _CRAWLED:
        return _CRAWLED[(app.config["DB_PATH"], role)]
    client = client_of(app, role, ids)
    found = {}
    for url, _endpoint in addresses(app, ids)[0]:
        try:
            r = follow(client, client.get(url))
        except Exception:                                          # tests/test_all_pages_no_500.py reports a page that falls
            continue
        if r.status_code != 200 or not (r.mimetype or "").startswith("text/html"):
            continue
        for form in forms_of(r.get_data(as_text=True)):
            action = form["action"] or url
            if action.startswith(SKIP_ACTIONS):
                continue
            found.setdefault((key_of(action), tuple(f["name"] for f in form["fields"])), (url, form))
    _CRAWLED[(app.config["DB_PATH"], role)] = found
    return found


class Base:
    """The base as it is after the crawl; restored before each try (sqlite backup, the WAL included)."""

    def __init__(self, db):
        self.db = db
        self.mem = sqlite3.connect(":memory:")
        src = sqlite3.connect(db)
        src.backup(self.mem)
        src.close()

    def restore(self):
        dst = sqlite3.connect(self.db)
        self.mem.backup(dst)
        dst.close()


def try_forms(app, role, ids, found, only=None):
    """[(action key, field, outcome)] — outcome: "kept", "not kept", "gone", an HTTP code ≥ 400, or "ERROR <traceback>"."""
    base = Base(app.config["DB_PATH"])
    out = []
    try:
        for (akey, _names), (url, form) in sorted(found.items()):
            for idx, new in changes(form["fields"])[:TRIES] if only is None else [
                    (i, n) for i, n in changes(form["fields"]) if (akey, form["fields"][i]["name"]) in only]:
                base.restore()
                client = client_of(app, role, ids)
                fields = changed(form["fields"], idx, new)
                name = fields[idx]["name"]
                try:
                    r = client.post(target(form, url), data=payload(form, fields))
                    if r.status_code >= 400:
                        out.append((akey, name, r.status_code))
                        continue
                    if r.status_code in (301, 302, 303):
                        follow(client, r)
                    again = [f for f in forms_of(follow(client, client.get(url)).get_data(as_text=True))
                             if (f["action"] or url) == (form["action"] or url) and [x["name"] for x in f["fields"]] == [x["name"] for x in form["fields"]]]
                    if not again:
                        out.append((akey, name, "gone"))
                        continue
                    now = again[0]["fields"][idx]
                    ok = now["checked"] == fields[idx]["checked"] if new == "toggle" else same(now.get("value"), new)
                    out.append((akey, name, "kept" if ok else "not kept"))
                except Exception:
                    out.append((akey, name, "ERROR " + traceback.format_exc(limit=-4)))
    finally:
        base.restore()
    return out


# --------------------------------------------------------------------------------------------------------------------------------------
# 1. nothing falls
# --------------------------------------------------------------------------------------------------------------------------------------

ROLES = ["owner", "office", "point", "client", "driver"]
FORMS_AT_LEAST = {"owner": 350, "office": 150, "point": 15, "client": 10, "driver": 3}


@pytest.mark.parametrize("role", ROLES)
def test_no_form_falls_whatever_one_field_holds(world, role):
    app, ids = world
    found = page_forms(app, role, ids)
    assert len(found) >= FORMS_AT_LEAST[role], (role, len(found))          # the crawl is real, not a row of redirects to «Вход»
    done = try_forms(app, role, ids, found)
    broken = [(a, f, o) for a, f, o in done if o == 500 or str(o).startswith("ERROR")]
    answered = [o for _a, _f, o in done if not isinstance(o, int)]          # 302/200: kept, not kept, gone — not a refusal
    assert len(answered) >= 0.6 * len(done), (role, len(answered), len(done))   # a broken session/CSRF would answer 400/403 to all
    assert not broken, "role %s:\n" % role + "\n\n".join("%s [%s]: %s" % b for b in broken)


# --------------------------------------------------------------------------------------------------------------------------------------
# 2. Enter presses the main button
# --------------------------------------------------------------------------------------------------------------------------------------

TYPED = ("text", "number", "tel", "email", "date", "time", "search", "url")
# (action key, the name=value of the first button): why Enter pressing it is right
ENTER_OK = {
    ("/orders/N/receipt/send", "kind=pdf"): "«Скачать PDF» of the receipt: a download, nothing is sent or changed",
    ("/catalog/own-price/inline", "do=save"): "the save of the cell",
    ("/catalog/item/N/own-price", "action=save"): "the save of the own price",
    ("/catalog/stage", "action=save"): "«Посмотреть» — the preview of the staged change, nothing applied",
    ("/chats/m/N/send", "quick=*"): "messenger.js sends the typed text on Enter, a quick phrase only by its own click",
    ("/my-point/messenger/send", "quick=*"): "the same messenger.js",
    ("/shop/messenger/send", "quick=*"): "the same messenger.js",
    ("/orders/bulk/tag", "mode=on"): "the tag typed is put: what Enter in the tag field means",
    ("/team/news/bulk", "how=extend"): "«Продлить»: the only typed field of the form is its date",
    ("/tasks/bulk", "how=done"): "«Выполнено» of the ticked tasks: the page asks to confirm a bulk change",
    ("/settings/channels/avito-N/brands", "do=preview"): "«Проверить»: «было → станет» first, nothing saved",
    ("/settings/channels/site/brands", "do=preview"): "the same",
    ("/settings/channels/b2b/brands", "do=preview"): "the same",
    ("/settings/channels/ch-N/brands", "do=preview"): "the same",
}


def _enter_key(akey, btn):
    name = "%s=%s" % (btn["name"], btn["value"])
    return (akey, name) if (akey, name) in ENTER_OK else (akey, "%s=*" % btn["name"])


@pytest.mark.parametrize("role", ["owner", "point", "client"])
def test_enter_presses_the_main_button(world, role):
    app, ids = world
    wrong = set()
    for (akey, _names), (url, form) in page_forms(app, role, ids).items():
        first = enter_button(form)
        typed = [f for f in form["fields"] if f["tag"] == "input" and f["type"] in TYPED and not f["disabled"]]
        if not first or not first["name"] or len(form["buttons"]) < 2 or not typed:
            continue
        if _enter_key(akey, first) not in ENTER_OK:
            wrong.add("%s (page %s): Enter presses «%s» %s=%s — put a hidden nameless button first or list it in ENTER_OK" % (
                akey, url, first["label"].strip(), first["name"], first["value"]))
    assert not wrong, "\n".join(sorted(wrong))


# --------------------------------------------------------------------------------------------------------------------------------------
# 3. what is kept stays kept
# --------------------------------------------------------------------------------------------------------------------------------------

KEEP = {
    "owner": {
        "/b2b/c/buyer": "kind manager name phone source", "/b2b/c/buyer/methods": "hands issues sells",
        "/b2b/c/buyer/status": "status", "/b2b/credit": "limit_flagman limit_key limit_partner limit_start on",
        "/b2b/referrals/settings": "from_flagman from_key from_partner rub_key rub_partner rub_start",
        "/b2b/settings": "support_phone", "/b2b/settings/rec": "rec_pct", "/b2b/settings/stock": "b1 b2 b3 b4 b5 min_show",
        "/chats/settings": "from tg to", "/clients/N/save": "car_brand car_model car_year name note",
        "/connections/accounts/N/contact-name": "contact_name", "/connections/accounts/N/modes": "chats_enabled chats_send feed_enabled",
        "/connections/accounts/N/problems-to": "problems_to", "/connections/accounts/N/responsible": "responsible",
        "/connections/accounts/N/sheet-label": "sheet_label", "/connections/accounts/N/title": "template",
        "/connections/bots": "limit to", "/connections/mail/defaults": "cc_self",
        "/connections/site": "callbacks hook_url min_stock to", "/connections/telegram": "chat_id",
        "/connections/vk/copy": "at_point done partial refuse", "/connections/webmim": "base_url login",
        "/dashboard/settings": "avito_growth_pct brand_share_pct drop_pct hot_sizes low_margin_pct refuse_pp",
        "/economics/params": "fee_pct promo_pct",
        "/finance/dds/settings": "auto_from cash_days cash_wallet prepay_wallet supplier_auto tk_wallet",
        "/finance/money/settings": "bank points_from start_balance supplier_prepay", "/finance/report/settings": "draft_time",
        "/orders/N/intercity": "carrier city enabled track", "/orders/N/save": "client_name client_phone deal_kind point_id responsible",
        "/orders/km/mail": "mail_body mail_subject",
        "/orders/km/settings": "answer_days mail_auto remind_answer remind_unsent send_file unsent_days",
        "/orders/report/rates": "handoff_fee kpi_orders kpi_tyres on oth_sale_fee",
        "/orders/settings/duty": "day0 day1 day2 day3 day4 day5", "/orders/settings/receipt": "address person position seller",
        "/orders/settings/reserve-words": "extend refuse took", "/orders/settings/responsible": "responsible",
        "/orders/settings/return-task": "days", "/orders/settings/stage/N/update": "hint limit_hours name on_board",
        "/orders/settings/tiktak/mail-hours": "from to", "/orders/templates/text": "body", "/orders/templates/wait-auto": "on",
        "/points/notify": "on", "/reviews/ask": "hours start", "/reviews/ask/auto": "on",
        "/reviews/yandex/N": "author point_id score text url", "/settings/calc-terms/general": "pct",
        "/settings/notify/mine": "hot sound", "/settings/roles/rename": "name",
        "/supplier/returns/schedule": "days mode time weekday", "/supplier/templates": "body subject",
        "/team/N/settings": "admins_only title", "/users/main-name": "name", "/users/office2/role": "display_name role",
        "/users/office2/sheet-label": "sheet_label", "/users/shop-responsible": "login", "/users/shop-responsible/backup": "login",
    },
    "client": {"/shop/profile": "phone", "/shop/shares/phone": "show"},
}


@pytest.mark.parametrize("role", sorted(KEEP))
def test_a_saved_setting_is_there_after_reload(world, role):
    app, ids = world
    wanted = {(a, f) for a, names in KEEP[role].items() for f in names.split()}
    found = page_forms(app, role, ids)
    done = try_forms(app, role, ids, found, only=wanted)
    if os.environ.get("FORMS_RECORD"):
        print("\nKEPT", role, sorted({(a, f) for a, f, o in done if o == "kept"}))
    seen = {(a, f) for a, f, _o in done}
    kept = {(a, f) for a, f, o in done if o == "kept"}               # two forms of one address (a setting, an «add» row): one keeps it
    lost = sorted("%s · %s: %s" % (a, f, o) for a, f, o in done if (a, f) not in kept)
    missing = sorted("%s · %s" % pair for pair in wanted - seen)
    assert not lost, "saved, reopened — not there (role %s):\n" % role + "\n".join(lost)
    assert not missing, "no such form or field on the pages any more — update KEEP if it was renamed on purpose:\n" + "\n".join(missing)
