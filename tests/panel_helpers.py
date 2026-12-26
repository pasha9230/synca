from __future__ import annotations

from datetime import datetime

from werkzeug.security import generate_password_hash

from tires_sync import store
from tires_sync.panel import create_app
from tires_sync.settings_store import init_settings
from helpers import catalog_xml, commodity_xml, settings_dict

REF_TEXT = (
    '<Shiny>\n<make name="Ikon Tyres">\n<model name="Test Model"/>\n<model name="Other Model"/>\n</make>\n'
    '<make name="Pirelli">\n<model name="Test Model"/>\n</make>\n'
    '<make name="Laufenn">\n<model name="G Fit"/>\n</make>\n</Shiny>'
)
UNLOAD = catalog_xml(
    commodity_xml(NNOMMODIF="100"),
    commodity_xml(NNOMMODIF="101", SMODEL="Test Model 2"),
    commodity_xml(NNOMMODIF="102", SMARKA="Лауфенн", SMODIFNAME="LAUFENN 205/55/16 G Fit", SMODEL="G Fit"),
    commodity_xml(NNOMMODIF="103", SMARKA="Неизвестный", SMODIFNAME="UNKNOWN 205/55/16 X", SMODEL="X"),
)


def make_app(tmp_path, with_data=True, **cfg):
    db = tmp_path / "t.db"
    conn = store.connect(db)
    init_settings(conn, settings_dict(), "2026-10-07T10:00:00")
    conn.close()
    unload = tmp_path / "unload.xml"
    reference = tmp_path / "reference.txt"
    if with_data:
        unload.write_bytes(UNLOAD)
        reference.write_text(REF_TEXT, encoding="utf-8")
    config = {
        "TESTING": True,
        "SECRET_KEY": "test-secret",
        "PASSWORD_HASH": generate_password_hash("pw", method="pbkdf2:sha256:1000"),
        "DB_PATH": str(db),
        "UNLOAD_PATH": str(unload),
        "REFERENCE_PATH": str(reference),
        "NOW": lambda: datetime(2026, 10, 7, 12, 0, 0),
    }
    config.update(cfg)
    return create_app(config)


def shared_mark_of(app) -> str:
    """The mark a session of the shared owner password carries (panel/common.shared_mark), for a session planted by a test."""
    from tires_sync.panel.common import shared_mark
    with app.app_context():
        return shared_mark()


def login(client) -> str:
    mark = shared_mark_of(client.application)
    with client.session_transaction() as session:
        session["user"] = "owner"
        session["epoch"] = 0
        session["csrf"] = "tok"
        session["pw"] = mark
        session.pop("acted", None)               # a new sign-in: its last action is not that of the one before
    return "tok"


def review(client) -> str:
    """The address of the page of the working draft (/draft/N), as «Подробнее» of the bar opens it: the changes of the settings pages pile up
    there and the pages stay where they are (the owner 2026-10-29)."""
    return client.get("/catalog/review").headers["Location"]


def post(client, url, tok, **data):
    if url.startswith("/draft/") and url.endswith("/confirm") and "rev" not in data:
        import re
        page = client.get(url[: -len("/confirm")]).get_data(as_text=True)
        found = re.search(r'name="rev" value="([0-9a-f]+)"', page)
        if found:
            data["rev"] = found.group(1)
    if url.endswith("/webmim/create") and "seen" not in data:                    # «Заказать в МИМ»: pressed from its window, as a person does
        import re
        found = re.search(r'name="seen" value="([0-9a-f]+)"', client.get(url[: -len("/webmim/create")]).get_data(as_text=True))
        if found:
            data["seen"] = found.group(1)
    if url == "/settings/draft" and "draft_rev" not in data:                    # the form «Общие» is sent from the page as it was opened
        import re
        page = client.get("/settings", headers={"Referer": "http://localhost/settings"}).get_data(as_text=True)   # the tab itself, not the last one
        found = re.search(r'name="draft_rev" value="([0-9a-f]*)"', page)
        assert found, "the form «Общие» has no draft_rev"
        data["draft_rev"] = found.group(1)
    if url == "/economics/sales/add" and "sale_token" not in data:               # a manual sale is one per opened form: open it as a person would
        import re
        page = client.get("/economics/sales/new?goods_id=%s" % data.get("goods_id", "")).get_data(as_text=True)
        found = re.search(r'name="sale_token" value="([0-9a-f]+)"', page)
        if found:
            data["sale_token"] = found.group(1)
    return client.post(url, data=dict({"csrf": tok}, **data))


def agree_return(client, card, tok="tok"):
    """«Согласовано с поставщиком» as a person presses it: with the date the form offers (nothing to offer: agreed already)."""
    import re
    found = re.search(r'name="return_date" value="([0-9-]+)"', client.get("/orders/%d" % card).get_data(as_text=True))
    return post(client, "/orders/%d/oth-agreed" % card, tok, return_date=found.group(1) if found else "")


def assert_card_closed_to_point(client, card_id, query=None, hidden=()):
    """The owner 13.11: a point (or the owner working as a point) opens no card of an order that is not its own sale: the answer is a
    redirect to «Рабочее место» searching the order (its WebMIM number, else its id), never the card; no data of the order is in the answer.
    `query`: the expected search; `hidden`: texts of the order that must be nowhere in the answer."""
    response = client.get("/orders/%d" % card_id)
    assert response.status_code == 302, (card_id, response.status_code)
    where = response.headers["Location"]
    assert where.startswith("/my-point?q="), where
    if query is not None:
        assert where == "/my-point?q=%s" % query, where
    body = response.get_data(as_text=True)
    assert "Redirecting" in body and "<h2" not in body and "Журнал" not in body, card_id
    for word in hidden:
        assert word not in body and word not in where, (card_id, word)
    return where
