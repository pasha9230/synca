"""Аудит 22.12, пункт 6 (#230): заказ из каталога клиента B2B уходит в канал Авито-аккаунта ответственного, а не в «B2B».

shop_cart всегда ставит заказу клиента ответственного (менеджер клиента / общий / владелец). Если у этого сотрудника есть «Подпись в
таблице заказов» (а у менеджеров она есть — по ней заполняется колонка «Аккаунт»), finance_split._order_labels берёт подпись раньше
«Откуда» — прибыль заказа B2B делится по долям Авито-аккаунта. Тест ПАДАЕТ на master — показ поведения; правило «подпись главнее»
записано в решении 09.12, поэтому нужно слово владельца. Имена и суммы вымышленные."""
from __future__ import annotations

from tires_sync import finance_split as fs, users
from test_channel_by_source import base
from test_finance_dash import NOW, db


def test_a_catalog_order_of_a_signed_manager_counts_in_b2b(tmp_path):
    conn = db(tmp_path)
    base(conn)                                                   # заказ 3 — «Каталог клиента», без чата
    users.add_user(conn, "manager", "pass-word-1", NOW, role="partner")
    users.set_sheet_label(conn, "manager", "Акк-1", NOW, "owner")
    conn.execute("UPDATE order_card SET responsible = 'manager' WHERE id = 3")   # как ставит shop_cart._b2b_manager / responsible()
    conn.commit()
    fs.ensure_auto_channels(conn, NOW)
    assert fs._order_labels(conn, [3])[3] == "B2B"               # было: «Акк-1»
