"""«Обзор» (the owner 2026-10-30): a short walk over the panel at the first sign-in, one set of steps per kind of role, shown on the role's
start page; every step lights an element of that page and says in a line what it is for. «Пропустить» and the last step remember it in the
person's account (user_pref «tour»), not in the browser; «Пройти обзор заново» (the user's menu) forgets it and opens the start page.
All the texts of the tour are here. A step names the section it is about (`need`): a role that cannot open the section never sees the step
(tests/test_tour.py: every step of a role points at an element of its start page). A step about a part the page draws only with data
(`when`: a return, a card, the catalog of a client set up) is left out while that part is not there; a tour left with nothing but «можно
пройти заново» is not shown at all (and not marked: it comes when there is something to show).

The markup (_tour.html) works without a script: a radio button per step, the frame and the window drawn by CSS (the client's catalog has
no script at all, its CSP; where the browser anchors, the dimmed page and the window follow the element there too). tour.js (the staff's
frame, the client's «Вид 2») dims the page but the element, scrolls to it, puts the window next to it with an arrow (a phone: a sheet),
moves them along on a scroll or a resize; ←/→ and Esc (the owner 2026-12-08). No element on the page now: the window in the middle."""
from __future__ import annotations

import re

from .. import user_prefs, users

PREF = "tour"
VERSION = 1
# a CSS selector of our own pages (the links of the menu by their address), written into an inline <style>: no «<», nothing could close it
SELECTOR = re.compile(r'^[a-z0-9 .#>:\[\]=_"/-]+$')

AGAIN = {"sel": "[data-tour=again]", "need": "self", "title": "Обзор можно пройти заново",
         "text": "Эта кнопка в вашем меню снова покажет обзор. Он больше не появится сам: отметка хранится в вашем аккаунте."}

STEPS = {
    # the owner, the partner, the manager of the chats, the observer: «/» (Главная)
    "staff": [
        {"sel": "[data-tour=attention]", "need": "home", "title": "Главная",
         "text": "Сводка дня: заказы, чаты, деньги. В блоке «Требует внимания» — то, что нужно сделать сейчас, с кнопкой перехода."},
        {"sel": '.sb-link[href="/orders"]', "phone": '.mobile-bottom-nav a[href="/orders"]', "need": "orders", "title": "Заказы",
         "text": "Все заказы по этапам. В карточке заказа — клиент, шины, сообщения и кнопки следующего шага."},
        {"sel": '.sb-link[href="/chats"]', "phone": '.mobile-bottom-nav a[href="/chats"]', "need": "chats", "title": "Чаты",
         "text": "Переписка с клиентами Авито. Отсюда отвечают клиенту и заводят заказ из чата."},
        {"sel": '.sb-link[href="/catalog"]', "phone": '.mobile-bottom-nav a[href="/catalog"]', "need": "catalog", "title": "Каталог",
         "text": "Все шины поставщиков: что в фиде, цены, остатки. Здесь включают и выключают позиции."},
        {"sel": '.sb-link[href="/settings"]', "need": "setup", "title": "Настройки",
         "text": "Наценки, порог остатка, бренды, уведомления точек. Правки сначала копятся в черновике, фид меняется только после «Применить». "
                 "Вкладка «История»: кто, когда и что поменял — настройки, объявления, точки; применённую версию настроек можно вернуть."},
        AGAIN,
    ],
    # the manager of a point: «/my-point» (Рабочее место)
    "point": [
        {"sel": '.sb-link[href="/my-point"]', "need": "mypoint", "title": "Рабочее место",
         "text": "Ваша стартовая страница: заказы, которые лежат на точке и едут к вам."},
        {"sel": ".mp-tabs", "need": "mypoint", "when": "point", "title": "Вкладки",
         "text": "«Едут», «На точке», «На ОТХ», «Согласование возврата» и «На возврат». Цифра — сколько заказов во вкладке; красным — то, что ждёт вас. "
                 "На телефоне вкладки внизу экрана."},
        {"sel": ".mp-search", "need": "mypoint", "when": "point", "title": "Поиск",
         "text": "Найти заказ точки по номеру заказа или перемещения, телефону или имени клиента: ищет по всем вкладкам и пишет, на какой лежит заказ."},
        {"sel": "[data-tour=handoff]", "need": "mypoint", "when": "point", "title": "Передать клиента",
         "text": "Клиент хочет шины, которых нет на точке? «Передать клиента» — раздел «Переданные клиенты»: что стало с переданными и форма для менеджера."},
        {"sel": ".mp-block > .mp-card:first-of-type", "need": "mypoint", "when": "cards", "title": "Карточка заказа",
         "text": "Сверху номер заказа и шины. Шины приехали — «Приехал». Клиент забрал — «Выдал». В последний день хранения в карточке "
                 "жёлтая строка «Клиент забрал заказ?». «Подробнее» — телефон клиента, перемещение, срок хранения и «Возврат»."},
        {"sel": ".mp-returns", "need": "mypoint", "when": "returns", "title": "Возврат поставщику",
         "text": "Шины, которые забирает поставщик. Водитель приезжает с актом МХ-3: подпишите акт, отдайте шины и отметьте это кнопкой под актом."},
        AGAIN,
    ],
    # the client (a buyer): «/shop» (Каталог); the cart and «Мои заказы» (the owner 2026-10-30)
    "client": [
        {"sel": "[data-tour=catalog]", "need": "shop", "when": "catalog", "title": "Каталог",
         "text": "Шины, которые есть в наличии, с вашими ценами за штуку. Сортировка — над таблицей."},
        {"sel": ".o2-filters", "phone": ".shop-ff-open", "need": "shop", "when": "catalog", "title": "Фильтры",
         "text": "Ширина, профиль, диаметр или несколько размеров через пробел, поиск, сезон, шипы. «Показать» применяет фильтры, "
                 "«Сбросить» убирает. Они запоминаются в вашем аккаунте."},
        {"sel": "#f-wh", "phone": ".shop-ff-open", "need": "shop", "when": "warehouses", "title": "Склад 1 и Склад 2",
         "text": "Шины лежат на двух складах. Выберите склад, чтобы видеть только его; в таблице склад указан у каждой шины."},
        {"sel": "[data-tour=cart]", "need": "shop", "when": "catalog", "title": "Корзина и заказ",
         "text": "«В корзину» в строке шины добавляет её с количеством. В корзине поправьте количество, выберите точку или доставку и "
                 "оформите заказ — менеджер свяжется. Статус заказов — в «Мои заказы»."},
        {"sel": "[data-tour=share]", "need": "shop", "when": "rows", "title": "Поделиться с клиентом",
         "text": "Отметьте шины галочками и нажмите «Поделиться» внизу: получится подборка со ссылкой для вашего покупателя. Ссылка "
                 "действует 3 дня; покупатель видит фото, размер, страну и вашу цену, ваши цены покупки и остатки — нет."},
        {"sel": '.shop-nav a[href="/shop/profile"]', "need": "shop", "when": "catalog", "title": "Рекомендованная цена и подборки",
         "text": "«Рекомендованная цена» — цена для ваших покупателей, видна в каталоге у каждой шины. В «Личном кабинете»: "
                 "«Управление ценами» (правила наценки и ручные цены) и «Мои подборки» (скопировать ссылку, отключить)."},
        {"sel": ".shop-inbox", "need": "shop", "when": "catalog", "title": "Заявки покупателей",
         "text": "Покупатель нажал «Хочу эти шины» на странице подборки — заявка приходит сюда. Меняйте статус, а «Оформить заказ» "
                 "кладёт шины заявки в вашу корзину."},
        {"sel": "[data-tour=calc]", "phone": '.shop-nav a[href="/shop/profile"]', "need": "shop", "when": "catalog", "title": "Шинный калькулятор",
         "text": "«Калькулятор» в меню (на телефоне — в «Личном кабинете»): сравните штатный размер с новым — разница диаметра, спидометр, клиренс и ширина диска. "
                 "«Найти шины этого размера в каталоге» откроет каталог с новым размером."},
        AGAIN,
    ],
}
assert all(SELECTOR.match(s[k]) for steps in STEPS.values() for s in steps for k in ("sel", "phone") if k in s), "a selector of the tour that <style> cannot hold"
# `phone`: the element a step lights on a phone (PHONE wide at most) where its own `sel` is hidden (the client's filters: in a closed sheet;
# the staff's menu: closed, the same section in the bar at the bottom)
PHONE = 720
# `when`: what of the page (_tour.html reads it from the page's own values) a step needs; «rows»: the catalog shows tyres now (their ticks)
WHEN = ("point", "cards", "returns", "catalog", "warehouses", "rows")     # «warehouses»: the catalog with both warehouses on for the client
# where the tour of a kind is shown (the endpoint of its start page)
START = {"staff": "index", "point": "mypoint_page", "client": "shop_page"}


def kind(role: str) -> str:
    return role if role in ("point", "client") else "staff"


def steps_for(role: str, perms: dict = None) -> list:
    """The steps of the role: only those about a section the person may open (`perms`: an own role, own ticks; else the role's)."""
    return [s for s in STEPS[kind(role)] if users.level(perms if perms is not None else role, s["need"]) >= users.VIEW]


def on_page(steps: list, has: dict) -> list:
    """The steps whose element the page draws now (`has`: WHEN → bool); [] when only «можно пройти заново» is left."""
    steps = [s for s in steps if not s.get("when") or has.get(s["when"])]
    return steps if any(s is not AGAIN for s in steps) else []


def done(conn, login: str) -> bool:
    return user_prefs.get(conn, login, PREF) is not None


def mark_done(conn, login: str, how: str, now: str) -> None:
    user_prefs.put(conn, login, PREF, {"v": VERSION, "how": how, "at": now}, now)     # «v»: which tour was passed (not compared yet)


def forget(conn, login: str) -> None:
    user_prefs.drop(conn, login, PREF)


def register(app) -> None:
    from flask import redirect, request, session

    from .common import current_user, get_conn, now_iso, safe_path

    @app.context_processor
    def tour_context():
        """`tour`: the steps to show on this page (the role's start page, the tour not passed yet), else []."""
        def tour(has=None):
            login = session.get("user")
            if not login or request.method != "GET":
                return []
            role = current_user()["role"]
            if current_user()["as_point"] is not None:                 # the owner as a point: their tour mark is the office's
                return []
            if request.endpoint != START[kind(role)] or done(get_conn(), login):
                return []
            return on_page(steps_for(role, current_user()["perms"]), has or {})
        return {"tour": tour, "tour_phone": PHONE}

    @app.route("/tour/done", methods=["POST"])
    def tour_done():
        """«Пропустить» or the last step: not shown again; back to the page it was on."""
        if current_user()["as_point"] is None:
            mark_done(get_conn(), current_user()["login"], "skip" if request.form.get("how") == "skip" else "end", now_iso())
        return redirect(safe_path(request.form.get("next", "")) or "/")

    @app.route("/tour/again", methods=["POST"])
    def tour_again():
        """«Пройти обзор заново»: forget the mark and open the start page of the role (the tour is shown there)."""
        if current_user()["as_point"] is None:
            forget(get_conn(), current_user()["login"])
        return redirect({"staff": "/", "point": "/my-point", "client": "/shop"}[kind(current_user()["role"])])
