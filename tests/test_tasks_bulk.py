"""The ticks of «Задачи» and «Уведомления» (the owner 2026-12-16): the same as a press on each row (rights, journal marked «(массово)»),
the rows that may not be pressed left with a reason, at most 500 at a time, «ко всем по фильтру», «Отменить» asks first."""
from __future__ import annotations

import re

from panel_helpers import post
from test_mypoint import manager
from test_tasks import as_user, card, new, open_ids, setup
from tires_sync import order_alerts, orders
from tires_sync.panel import routes_tasks


def flashes(client):
    with client.session_transaction() as s:
        return " ".join(m for _, m in s.get("_flashes", []))


def bulk(client, tok="tok", **form):
    form.setdefault("back", "/tasks")
    return post(client, "/tasks/bulk", tok, **form)


def journal(conn, order_id):
    return [r[0] for r in conn.execute("SELECT text FROM order_event WHERE order_id = ? AND kind = 'task' ORDER BY id", (order_id,))]


def test_the_page_has_the_ticks_and_the_bar_only_for_those_who_close(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    new(client, tok, title="Первая")
    page = client.get("/tasks").get_data(as_text=True)
    assert 'action="/tasks/bulk"' in page and 'form="bulk-tasks"' in page and "Выбрать все" in page and "Снять выбор" in page
    assert 'class="chk-sq" name="ids"' in page and "Ко всем по фильтру (1)" in page
    assert "Продлить на 2 рабочих дня" not in page                                  # no task of a return: no such button


def test_bulk_done_is_the_sum_of_single_presses_and_marks_the_journal(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    order_id = card(conn)
    new(client, tok, title="Первая", order_id=str(order_id))
    new(client, tok, title="Вторая")
    a, b = open_ids(conn)
    assert bulk(client, tok, how="done", ids=[str(a), str(b)], result="Сделано").status_code == 302
    assert open_ids(conn) == []
    assert "Применено: 2." in flashes(client)
    rows = conn.execute("SELECT done_by, cancelled_at FROM callback_task WHERE id IN (?, ?)", (a, b)).fetchall()
    assert rows == [("owner", None), ("owner", None)]
    assert any(t.startswith("Задача выполнена (массово): ") and t.endswith("— Сделано") for t in journal(conn, order_id))
    audit = conn.execute("SELECT COUNT(*) FROM audit WHERE action = 'callback_done' AND detail LIKE '%mass%'").fetchone()[0]
    assert audit == 2
    assert bulk(client, tok, how="done", ids=[str(a)]).status_code == 302                # closed stays closed: skipped with its reason
    assert "Применено: 0. Пропущено: 1 (уже закрыта — 1)." in flashes(client)


def test_cancel_asks_first_without_the_script_then_cancels(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    new(client, tok, title="Первая")
    new(client, tok, title="Вторая")
    a, b = open_ids(conn)
    page = bulk(client, tok, how="cancel", ids=[str(a), str(b)])
    html = page.get_data(as_text=True)
    assert page.status_code == 200 and "Да, отменить 2" in html and 'name="confirm" value="yes"' in html
    assert open_ids(conn) == [a, b]                                                    # the question changed nothing
    assert bulk(client, tok, how="cancel", ids=[str(a), str(b)], confirm="yes").status_code == 302 and open_ids(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM callback_task WHERE cancelled_at IS NOT NULL").fetchone()[0] == 2


def test_a_point_closes_only_its_own_and_the_others_are_skipped(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    gamma = manager(app, conn, alpha)
    manager(app, conn, beta, "delta")
    own, other = card(conn, alpha), card(conn, beta, "+79005556677")
    new(client, tok, title="Офису", assignee="zaman")
    new(client, tok, title="Точке Бета", assignee="delta", order_id=str(other))
    new(client, tok, title="Точке Альфа", assignee="gamma", order_id=str(own))
    office_task, beta_task, alpha_task = open_ids(conn)
    page = gamma.get("/tasks").get_data(as_text=True)
    assert 'form="bulk-tasks"' in page and "Продлить" not in page
    assert bulk(gamma, "tok", how="done", ids=[str(office_task), str(beta_task), str(alpha_task)]).status_code == 302
    assert open_ids(conn) == [office_task, beta_task]
    assert "Применено: 1. Пропущено: 2 (чужая задача — 2)." in flashes(gamma)


def test_the_observer_gets_no_ticks_and_is_refused(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    from tires_sync import users
    users.add_user(conn, "watcher", "пароль-для-теста-1", "2026-10-23T12:00:00", role="viewer")
    conn.commit()
    new(client, tok, title="Первая")
    watcher = as_user(app, conn, "watcher")
    assert 'form="bulk-tasks"' not in watcher.get("/tasks").get_data(as_text=True)
    assert bulk(watcher, "tok", how="done", ids=[str(open_ids(conn)[0])]).status_code == 403
    assert len(open_ids(conn)) == 1


def test_the_limit_and_nothing_ticked(tmp_path, monkeypatch):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    for n in range(3):
        new(client, tok, title="Задача %d" % n)
    ids = [str(i) for i in open_ids(conn)]
    monkeypatch.setattr(routes_tasks, "BULK_MAX", 2)
    assert bulk(client, tok, how="done", ids=ids).status_code == 302
    assert "не больше 2 задач, выбрано 3" in flashes(client) and len(open_ids(conn)) == 3
    bulk(client, tok, how="done")
    assert "Не выбрано ни одной задачи" in flashes(client)
    bulk(client, tok, how="wipe", ids=ids)
    assert "Выберите действие" in flashes(client) and len(open_ids(conn)) == 3


def test_all_by_the_filter_takes_the_filter_of_now_and_stops_at_the_limit(tmp_path, monkeypatch):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    new(client, tok, title="Мне 1")
    new(client, tok, title="Мне 2")
    new(client, tok, title="Мне 3")
    new(client, tok, title="Заману", assignee="zaman")
    zaman_task = open_ids(conn)[-1]
    monkeypatch.setattr(routes_tasks, "BULK_MAX", 2)
    assert bulk(client, tok, how="done", scope="filter", tab="all", to="owner", due="", kind="").status_code == 302
    text = flashes(client)
    assert "Применено: 2." in text and "Ещё 1 по фильтру" in text
    assert len(open_ids(conn)) == 2 and zaman_task in open_ids(conn)                    # «Кому: owner»: never Заман's
    bulk(client, tok, how="done", scope="filter", tab="all", to="owner")
    assert open_ids(conn) == [zaman_task]


def test_the_real_limit_is_500():
    assert routes_tasks.BULK_MAX == 500


# ---- «Уведомления» -------------------------------------------------------------------------------------------------------------------

def _alerts(conn):
    a = orders.create_card(conn, {"client_name": "Ольга"}, "2026-10-23T12:00:00", "система")
    b = orders.create_card(conn, {"client_name": "Пётр"}, "2026-10-23T12:00:00", "система")
    orders.add_event(conn, a, "2026-10-23T12:00:00", "система", "notify", "Оповещение не отправлено: нет ВК")
    orders.add_event(conn, b, "2026-10-23T12:00:00", "система", "reserve", "Оповещение о конце резерва")
    conn.commit()
    return a, b


def open_events(conn):
    return {e["id"] for e in order_alerts.open_alerts(conn, "owner")}


def event_of(conn, order_id, kind):
    return conn.execute("SELECT id FROM order_event WHERE order_id = ? AND kind = ?", (order_id, kind)).fetchone()[0]


def picks(html):
    return re.findall(r'name="picks" value="([^"]+)"', html)


def test_alerts_ticks_accept_only_the_ticked_rows(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    a, b = _alerts(conn)
    html = client.get("/alerts").get_data(as_text=True)
    found = picks(html)
    assert 'action="/alerts/bulk"' in html and len(found) == 2 and "Принять" in html
    red, yellow = event_of(conn, a, "notify"), event_of(conn, b, "reserve")
    assert {red, yellow} <= open_events(conn)
    first = next(p for p in found if p.startswith("o%d|" % a))
    assert post(client, "/alerts/bulk", tok, how="accept", picks=[first]).status_code == 302
    assert "Применено: 1." in flashes(client)
    assert red not in open_events(conn) and yellow in open_events(conn)
    who = conn.execute("SELECT author FROM order_event_ack WHERE login = 'owner'").fetchall()
    assert who and all(w[0].endswith("(массово)") for w in who)
    assert post(client, "/alerts/bulk", tok, how="accept", picks=[first]).status_code == 302    # gone from the page: skipped
    assert "уже нет в уведомлениях" in flashes(client)


def test_alerts_a_record_come_after_loading_is_never_taken(tmp_path):
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    a, b = _alerts(conn)
    first = next(p for p in picks(client.get("/alerts").get_data(as_text=True)) if p.startswith("o%d|" % a))
    orders.add_event(conn, a, "2026-10-23T12:01:00", "система", "notify", "Оповещение не отправлено: опоздало")
    conn.commit()
    new_id = conn.execute("SELECT MAX(id) FROM order_event").fetchone()[0]
    assert new_id in open_events(conn)
    post(client, "/alerts/bulk", tok, how="accept", picks=[first])
    assert new_id in {e["id"] for e in order_alerts.open_alerts(conn, "owner")}


def test_alerts_take_is_the_staffs_and_the_limit(tmp_path, monkeypatch):
    from tires_sync.panel import routes_alerts
    app, client, tok, conn, alpha, beta = setup(tmp_path)
    a, b = _alerts(conn)
    found = picks(client.get("/alerts").get_data(as_text=True))
    post(client, "/alerts/bulk", tok, how="take", picks=found)
    assert "Пропущено: 2 (это не переданный клиент — 2)" in flashes(client)
    gamma = manager(app, conn, alpha)
    assert post(gamma, "/alerts/bulk", "tok", how="take", picks=found).status_code == 403
    monkeypatch.setattr(routes_alerts, "BULK_MAX", 1)
    post(client, "/alerts/bulk", tok, how="accept", picks=found)
    assert "не больше 1 уведомлений, выбрано 2" in flashes(client)
    assert {event_of(conn, a, "notify"), event_of(conn, b, "reserve")} <= open_events(conn)
