"""Enter in a field of a settings form saves the whole form (the audit of 2026-12-25: «сохранил → перезагрузил → не на месте»).

A browser's Enter presses the FIRST submit button of the form. In «Настройки» that was «Добавить правило»: Enter in «Минимальный
остаток» or any other field sent an empty brand → «Выберите бренд…», nothing saved. The form now starts with a hidden nameless button:
Enter = the main «В черновик». «Бренды и наценки» (Каналы продаж → Общие настройки) already had «В черновик» above the rows: kept so by
its own test. Each test posts the form the way a browser does on Enter — every field as rendered, one changed, plus the first submit
button — then reopens the page."""
from __future__ import annotations

from html.parser import HTMLParser

from werkzeug.datastructures import MultiDict

from panel_helpers import login, make_app, post


class _Form(HTMLParser):
    """The fields and the submit buttons (tree order) of the form whose action is ACTION and id is FORM_ID (if given), own or by form=."""

    def __init__(self, action: str, form_id: str = ""):
        super().__init__(convert_charrefs=True)
        self.action, self.form_id = action, form_id
        self.inside, self.found, self.fields, self.buttons, self.select = False, False, [], [], None

    def _mine(self, a) -> bool:
        return self.inside or (self.form_id and a.get("form") == self.form_id)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.inside = a.get("action") == self.action and (not self.form_id or a.get("id") == self.form_id) and not self.found
            self.found = self.found or self.inside
            return
        if a.get("form") and a.get("form") != self.form_id and tag in ("input", "select", "button", "textarea"):
            return                                                    # a field of another form placed here
        if not self._mine(a):
            return
        kind = (a.get("type") or ("submit" if tag == "button" else "text")).lower()
        if kind == "submit" and tag in ("button", "input"):
            self.buttons.append((a.get("name") or "", a.get("value", "")))
        elif tag == "input" and a.get("name") and kind not in ("button", "reset", "file", "image"):
            if kind in ("checkbox", "radio") and "checked" not in a:
                return
            self.fields.append([a["name"], a.get("value", "on" if kind == "checkbox" else "")])
        elif tag == "select" and a.get("name"):
            self.select = [a["name"], None]
            self.fields.append(self.select)
        elif tag == "option" and self.select is not None and (self.select[1] is None or "selected" in a):
            self.select[1] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.inside = False
        elif tag == "select":
            self.select = None


def _form(html: str, action: str, form_id: str = "") -> _Form:
    parsed = _Form(action, form_id)
    parsed.feed(html)
    assert parsed.found, action
    return parsed


def _enter(client, form: _Form, action: str, **changed):
    data = MultiDict([(k, changed.get(k, v)) for k, v in form.fields if v is not None])
    name, value = form.buttons[0]
    if name:                                                          # what Enter presses goes with the form
        data.add(name, value)
    return client.post(action, data=data)


def _value(form: _Form, name: str):
    return next(v for k, v in form.fields if k == name)


def test_enter_in_the_general_settings_saves_the_change(tmp_path):
    client = make_app(tmp_path).test_client()
    login(client)
    form = _form(client.get("/settings").get_data(as_text=True), "/settings/draft")
    assert form.buttons[0][0] == "", "Enter must press the main «В черновик», not %r" % (form.buttons[0],)
    new = str(int(_value(form, "min_stock") or 0) + 3)
    r = _enter(client, form, "/settings/draft", min_stock=new)
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    again = _form(client.get("/settings").get_data(as_text=True), "/settings/draft")
    assert _value(again, "min_stock") == new


def test_a_rule_picked_in_the_new_row_is_kept_by_the_main_save(tmp_path):
    """«за 4 шт.»: a brand picked in the new row, then «В черновик» (or Enter) instead of «Добавить правило» — the rule is added, not lost."""
    client = make_app(tmp_path).test_client()
    login(client)
    form = _form(client.get("/settings").get_data(as_text=True), "/settings/draft")
    r = _enter(client, form, "/settings/draft", p4_brand="*")
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    page = client.get("/settings").get_data(as_text=True)
    assert 'name="p4_del"' in page, "the rule «Все бренды» is listed with its «удалить» tick"


def test_enter_in_the_brand_table_saves_every_row_not_only_the_first(tmp_path):
    client = make_app(tmp_path).test_client()
    tok = login(client)
    for brand in ("IKON TYRES", "LAUFENN"):                           # two brands with percents: the table has rows r0 and r1
        post(client, "/settings/pricing", tok, scope="brand", supplier="1", brand=brand,
             winter_form="1", winter_small="5", winter_large="6", winter_on="on")
    page = client.get("/settings/channels/general").get_data(as_text=True)
    form = _form(page, "/settings/pricing", "pt-1")
    assert form.buttons[0][0] == "", "Enter must press the table's «В черновик», not %r" % (form.buttons[0],)
    second = sorted({k.split("_")[0] for k, _v in form.fields if k[:1] == "r" and k[1:2].isdigit()})[1]
    field = "%s_winter_small" % second
    old = _value(form, field)
    new = str(round(float(old or 0) + 3, 2))
    r = _enter(client, form, "/settings/pricing", **{field: new})
    assert r.status_code == 302, r.get_data(as_text=True)[:300]
    again = _form(client.get("/settings/channels/general").get_data(as_text=True), "/settings/pricing", "pt-1")
    assert float(_value(again, field)) == float(new), (field, old, new)
