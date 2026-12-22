"""Аудит 22.12 (п.1) и решение владельца 22.12: «Разъединить» нельзя, пока на объединённом заказе есть оплата или предоплата — иначе
после разъединения эти деньги считались дважды (ДДС 80 000 вместо 40 000, ложная задача «Вернуть клиенту»). Сама ничего не переносит:
офис переносит оплату вручную, потом разъединяет. Имена и суммы вымышлены."""
from __future__ import annotations

import pytest

from test_money_complex_orders import (NOW, TODAY, cheap_hashes, done, debts, money_total, once, prepay_card, prepay_cash, receipt, revenue,  # noqa: F401
                                       world)
from test_order_partial import card, stage

from tires_sync import finance, money_refund, order_merge
from tires_sync import finance_recipients as fr


def _merged(conn, pid):
    a = card(conn, pid)
    b = card(conn, pid, name="Пётр Б.", phone="+7 900 000 00 02")
    return a, b, order_merge.merge(conn, [a, b], stage(conn, "at_point"), NOW, "o", client_from=a)


def _row(conn, order_id):
    return conn.execute("SELECT id FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (order_id,)).fetchone()[0]


def test_a_transfer_on_the_merged_order_blocks_unmerge_until_moved(world):
    """А и Б по 20 000 объединили в В; клиент перевёл Анне 40 000 за В. «Разъединить» не даёт: сначала перенести оплату. Ничего не
    изменилось (В живой, А и Б в «Отмене», перевод на В). Офис перенёс перевод: по 20 000 на А и на Б — разъединяет; клиент забрал оба:
    каждый рубль один раз — 40 000, «Вернуть клиенту» не предлагается."""
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    receipt(conn, "anna", 40000, order_id=new)
    why = order_merge.why_not_unmerge(conn, new)
    assert why and "перенесите оплату" in why and "Получено на карту" in why
    with pytest.raises(order_merge.MergeError):
        order_merge.unmerge(conn, new, NOW, "o")
    assert order_merge.is_target(conn, new)
    assert conn.execute("SELECT COUNT(*) FROM finance_card_receipt WHERE order_id = ? AND deleted_at = ''", (new,)).fetchone()[0] == 1
    names = fr.label_fn(conn, "owner")
    finance.update_receipt(conn, _row(conn, new), TODAY, "anna", "20000", str(a), "", NOW, "t", {"anna"}, names)
    receipt(conn, "anna", 20000, order_id=b)
    conn.commit()
    assert order_merge.why_not_unmerge(conn, new) is None
    order_merge.unmerge(conn, new, NOW, "o")
    done(conn, a)
    done(conn, b)
    assert revenue(conn) == 40000
    assert not money_refund.open_sums(conn, "owner")
    assert once(conn) == 40000 and money_total(conn) == 40000


def test_a_prepayment_on_the_merged_order_blocks_unmerge(world):
    """Предоплата наличными, отмеченная в карточке В, тоже держит «Разъединить»."""
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    prepay_cash(conn, new, "5000", partial=True)
    why = order_merge.why_not_unmerge(conn, new)
    assert why and "предоплата" in why and "Предоплата" in why


def test_a_b2b_payment_on_the_merged_order_blocks_unmerge(world):
    """Оплата B2B-клиента, записанная на В, тоже держит «Разъединить»."""
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    conn.execute("INSERT INTO b2b_money (login, kind, amount, order_id, day, at, author) VALUES ('shop1', 'pay', 1000, ?, ?, ?, 't')",
                 (new, TODAY, NOW))
    conn.commit()
    assert "B2B" in order_merge.why_not_unmerge(conn, new)
    conn.execute("UPDATE b2b_money SET undone_at = ? WHERE order_id = ?", (NOW, new))
    conn.commit()
    assert order_merge.why_not_unmerge(conn, new) is None


def test_no_money_on_the_merged_order_unmerges_as_before(world):
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    assert order_merge.why_not_unmerge(conn, new) is None
    assert sorted(order_merge.unmerge(conn, new, NOW, "o")) == sorted([a, b])


def test_a_card_prepayment_on_the_merged_order_asks_for_the_tick_first(world):
    """Предоплата «Перевод на карту» на В: её запись «Получено на карту» сделала сама карточка — отказ говорит про галочку (снятие
    удаляет и эту запись), а не «поменяйте номер заказа» (перенесённая запись удалилась бы потом уже с другого заказа)."""
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    prepay_card(conn, new, "anna", amount="5000", partial=True)
    why = order_merge.why_not_unmerge(conn, new)
    assert "галочку" in why and "удалится сама" in why


def test_a_point_cash_handed_over_on_the_merged_order_blocks_unmerge(world):
    """Наличную предоплату точка сдала в кассу, пока заказ жил в В (money_handover_cash на В): разъединить — после отмены сдачи."""
    conn, pid, ids = world
    a, b, new = _merged(conn, pid)
    hid = conn.execute("INSERT INTO money_handover (day, receiver, amount, created_at) VALUES (?, 'alfa', 3000, ?)", (TODAY, NOW)).lastrowid
    conn.execute("INSERT INTO money_handover_cash (handover_id, order_id, receiver, amount) VALUES (?, ?, 'alfa', 3000)", (hid, new))
    conn.commit()
    assert "Сдал в кассу" in order_merge.why_not_unmerge(conn, new)
    conn.execute("UPDATE money_handover SET deleted_at = ? WHERE id = ?", (NOW, hid))
    conn.commit()
    assert order_merge.why_not_unmerge(conn, new) is None
