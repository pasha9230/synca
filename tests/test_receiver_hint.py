"""«Кто получил»: where to add a missing receiver (the owner 2026-12-23: a participant of «Раздел прибыли» without a login of the panel was
not in the list). The administrator gets the link to «Получатели денег», the operator whom to ask. Names and sums are made up."""
from __future__ import annotations

import pytest

from test_entity_card import as_role, new_order, setup as catalog_setup

from tires_sync import users

LINK = 'href="/finance/money/dds?v=opens&amp;open=recipients#recipients"'


@pytest.fixture(autouse=True)
def cheap_hashes(monkeypatch):
    monkeypatch.setattr(users, "HASH_METHOD", "pbkdf2:sha256:1000")


def test_the_owner_sees_where_to_add_a_receiver(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    assert LINK in owner.get("/orders/new").get_data(as_text=True)
    cid = new_order(owner, tok)
    card = owner.get("/orders/%d" % cid).get_data(as_text=True)
    assert "data-receiver-hint" in card and LINK in card
    assert LINK in owner.get("/finance/money/card").get_data(as_text=True)


def test_the_operator_is_told_whom_to_ask(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    cid = new_order(owner, tok)
    chats = as_role(app, conn, "chats")
    card = chats.get("/orders/%d" % cid).get_data(as_text=True)
    assert "data-receiver-hint" in card and LINK not in card and "Попросите администратора" in card


def test_the_link_opens_the_block_of_receivers(tmp_path):
    app, owner, tok, conn = catalog_setup(tmp_path)
    html = owner.get("/finance/money/dds?v=opens&open=recipients").get_data(as_text=True)
    assert 'id="recipients"' in html and "data-recipients open" in html
