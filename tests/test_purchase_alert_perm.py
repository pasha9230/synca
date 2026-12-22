"""Аудит 22.12: «Закупка изменилась» в Telegram/VK — только тем, кому можно «Видеть закупку» (не всем с правом «деньги»). Человек, которому администратор выключил «Видеть закупку», в панели закупку не видит
(purchase_alert.may_see → False, /prices/purchase → 403), но получает сообщение с ценами закупки «было → стало» по каждой шине."""
from __future__ import annotations

import json

from test_purchase_alert import DAY, _cycle, _ready, _sent
from tires_sync import cli, purchase_alert, roles, users


def test_purchase_prices_never_go_to_someone_who_may_not_see_the_purchase(tmp_path, monkeypatch):
    conn = _ready(tmp_path, a=1000.0)
    users.add_user(conn, "zaman", "Passw0rd-long-enough", DAY, role="partner")
    conn.execute("UPDATE panel_user_role SET perms = ? WHERE login = 'zaman'", (json.dumps({"rights": {"see_purchase": 0}}),))
    conn.commit()
    perms = roles.perms_of(conn, "zaman")
    assert users.has_right(perms, "money") and not users.has_right(perms, "see_purchase")
    assert purchase_alert.may_see(conn, "zaman") is False              # панель: закупку не видит
    sent = _sent(monkeypatch)
    _cycle(conn, "2026-11-06T09:00:00", a=1200.0)
    cli._alert_purchase(conn, None, now=DAY)
    told = [logins for logins, _text in sent["people"]]
    assert "zaman" not in purchase_alert.people(conn)
    assert "zaman" not in sum(told, []), "закупка ушла в Telegram тому, у кого выключено «Видеть закупку»: %r" % sent["people"]


def test_a_partner_with_the_purchase_on_is_still_told(tmp_path, monkeypatch):
    conn = _ready(tmp_path, a=1000.0)
    users.add_user(conn, "zaman", "Passw0rd-long-enough", DAY, role="partner")
    assert purchase_alert.may_see(conn, "zaman") is True
    assert "zaman" in purchase_alert.people(conn)


def test_the_purchase_never_goes_to_the_channels_of_critical(tmp_path, monkeypatch):
    """«Уведомления → Каналы», событие «Критичное»: чаты вписывает владелец, права там не проверяются — закупку туда не шлём;
    остальное критичное уходит в каналы, как раньше."""
    from tires_sync import critical, notify_channels, order_notify
    conn = _ready(tmp_path, a=1000.0)
    fanned = []
    monkeypatch.setattr(notify_channels, "fanout", lambda conn, box, kind, text, now, **kw: fanned.append((kind, text)) or 0)
    monkeypatch.setattr(order_notify, "tell_people", lambda *a, **kw: "Telegram: отправлено")
    _cycle(conn, "2026-11-06T09:00:00", a=1200.0)
    cli._alert_purchase(conn, None, now=DAY)
    assert not [t for _k, t in fanned if "Закупка" in t], fanned
    critical.tell(conn, None, ["owner"], "Авито не принял фид", DAY, telegram_ok=True)
    assert ("critical", "Авито не принял фид") in fanned
