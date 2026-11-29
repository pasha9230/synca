"""Только страница прокручивается целиком (слово владельца 2026-11-09: «убери внутренний скрол — везде, например в заказе»).

Блоки страницы (окно заказа «Нового вида», чаты обоих видов, массовые действия, шаблоны сообщений, фильтры магазина,
таблицы брендов) не имеют своей высоты с прокруткой внутри. Выпадающие окна, модальные окна и каркас страницы
(.sidebar) прокручиваются как раньше; прокрутка таблиц вбок (overflow-x) остаётся.
Исключение (слово владельца 2026-11-13: «Нужно чтобы чат отдельно скролился и была зафиксирована информация в шапке страницы»):
на широком экране лента открытого чата (.chat-box) прокручивается сама, шапка чата и поле ответа стоят на месте; на телефоне — как было."""
import re
from pathlib import Path

PANEL = Path(__file__).resolve().parent.parent / "src" / "tires_sync" / "panel"
STATIC = PANEL / "static"


def css(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def rules(text: str, selector: str) -> list:
    """Тела всех правил, у которых в списке селекторов есть ровно этот селектор."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    found = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
        if selector in [s.strip() for s in sel.split(",")]:
            found.append(re.sub(r"\s+", "", body))
    return found


def scrolls(body: str) -> bool:
    """Своя прокрутка по вертикали: overflow / overflow-y auto|scroll или высота, ограниченная max-height / height."""
    return bool(re.search(r"(^|;)overflow(-y)?:(auto|scroll)", body) or re.search(r"(^|;)(max-)?height:(calc|max|min|\d)", body))


PAGE_BLOCKS = [
    ("office2.css", "body.o2-card .o2c-body"),          # окно заказа: три колонки
    ("office2.css", "body.o2-card .o2c-scroll"),
    ("office2.css", "body.o2 .o2-bulk"),                # массовые действия
    ("office2.css", "body.o2 .o2-bulk-body"),
    ("office2.css", "body.o2 .o2-bulk-list"),
    ("office2-pages.css", ".o2 .chats-layout.o2-cl"),   # чаты «Нового вида»
    ("office2-pages.css", ".o2 .o2-cl-list"),
    ("office2-pages.css", ".o2 .o2-cl-pane"),
    ("office2-pages.css", ".o2 .o2-cl-msgs"),
    ("panel.css", ".chats-list"),                       # чаты старого вида
    ("panel.css", ".chat-thread"),
    ("point.css", "body.pt-chats-page.is-chat-open .chats-list"),    # чаты точки на телефоне
    ("point.css", "body.pt-chats-page .chat-thread"),
    ("audit.css", ".tpl2-list"),                        # шаблоны сообщений
    ("shop.css", ".shop-blist"),                        # фильтры магазина
]


def test_shop_filters_scroll_with_the_page():
    # на большом экране фильтры идут со страницей; на телефоне это шторка снизу (position:fixed), она прокручивается сама, как окно
    assert not scrolls(rules(css("shop.css"), ".shop2-side")[0])


def test_page_blocks_have_no_scroll_of_their_own():
    for name, selector in PAGE_BLOCKS:
        found = rules(css(name), selector)
        assert found, (name, selector)               # the rule is still there: a renamed selector must not pass unchecked
        for body in found:
            assert not scrolls(body), (name, selector, body)


def test_no_fixed_height_of_the_order_window_or_the_chats():
    assert "100vh - 150px" not in css("office2.css") and "100vh - 170px" not in css("office2.css")
    outside = "\n".join(line for line in css("office2-pages.css").splitlines() if "[data-chat-box]" not in line)
    assert "height:calc(100vh" not in outside                   # the chat box of a wide screen only (the owner 13.11)


def test_the_open_chat_scrolls_by_itself_on_a_wide_screen_only():
    for name, box, thread in (("panel.css", ".chats-layout .chats-main[data-chat-box]", ".chats-layout .chats-main[data-chat-box] > .chat-thread"),
                              ("office2-pages.css", ".o2 .o2-cl-pane[data-chat-box]", ".o2 .o2-cl-pane[data-chat-box]>.o2-cl-msgs")):
        text = css(name)
        assert text.index("1101px") < text.index(box), name                                      # inside the wide screen's rules only
        assert any(scrolls(b) for b in rules(text, thread)), (name, thread)                  # the messages scroll by themselves
        assert any("position:sticky" in b for b in rules(text, box)), (name, box)            # the head and the reply field stay in place


def test_side_blocks_do_not_stick_taller_than_the_screen():
    # а sticky-блок без своей высоты, выше экрана, обрезал бы свой низ: массовые действия и фильтры магазина идут со страницей
    assert not any("position:sticky" in b for b in rules(css("office2.css"), "body.o2 .o2-bulk"))
    assert not any("position:sticky" in b for b in rules(css("shop.css"), ".shop-side"))


def test_a_long_chat_list_does_not_stretch_the_chat():
    # без своей высоты строка сетки была бы высотой со весь список чатов: лента и поле ответа уехали бы вниз
    body = rules(css("office2-pages.css"), ".o2 .chats-layout.o2-cl")[0]
    assert "align-items:start" in body


def test_the_reply_field_of_the_new_view_stays_at_the_bottom():
    body = rules(css("office2-pages.css"), ".o2 .o2-cl-comp")[0]
    assert "position:sticky" in body and "bottom:0" in body


def test_brand_tables_in_templates_have_no_height_of_their_own():
    for name in ("_client_brands.html", "_exclusions.html"):
        text = (PANEL / "templates" / name).read_text(encoding="utf-8")
        assert "max-height" not in text and "overflow:auto" not in text, name


def test_popups_modals_and_the_frame_keep_their_scroll():
    panel = css("panel.css")
    assert any("overflow-y:auto" in b for b in rules(panel, ".sidebar"))
    assert any("overflow:auto" in b for b in rules(panel, ".modal-backdrop"))
    assert any("overflow-y:auto" in b for b in rules(panel, ".suggest"))
    assert any("overflow-y:auto" in b for b in rules(css("bell.css"), ".bell-list"))
    assert any("overflow-y:auto" in b for b in rules(css("topbar.css"), ".as-point-pop"))
    assert any("overflow:auto" in b for b in rules(panel, ".cols-menu .menu-list"))
    assert any("overflow-y:auto" in b for b in rules(css("office2-pages.css"), ".o2 .o2-cl-panel"))   # панель заказа у чата: окно на краю экрана
    assert any("overflow-x:auto" in b for b in rules(panel, ".table-wrap"))


def test_the_chat_opens_at_the_last_message():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "function chatToEnd()" in js
    # «Чаты» with no anchor; the order card (ТЗ №87, instead of the owner's 2026-11-09) only back from a send there (#order-chat): the page
    # is never moved to the end on opening, F5, «Сохранить» or a new stage; a list put back beside the chat in the same box wins
    assert 'var inOrder = !!(orderChat && chatThread && orderChat.contains(chatThread));' in js
    assert 'if (chatThread && !chatListHeld && ((!window.location.hash && !inOrder) || window.location.hash === "#order-chat")) {\n    chatToEnd();' in js
    assert "data-open-end" not in js and "data-open-end" not in (PANEL / "templates" / "_order_chat.html").read_text(encoding="utf-8")
    assert 'img.addEventListener("load", function () { if (!chatMoved) chatToEnd(); });' in js   # фото грузятся позже
    assert "thread.scrollTop" not in js          # лента без своей прокрутки: новое сообщение показывает страница


def test_one_scroll_the_window_scrolls_the_page():
    # слово владельца 2026-11-28: одна прокрутка — окна; у .main нет своей, каркас растёт со страницей, меню стоит на месте
    panel = css("panel.css")
    main = rules(panel, ".main")
    assert main and not any(scrolls(b) for b in main)
    app = rules(panel, ".app")
    assert app and not any(re.search(r"(^|;)height:", b) for b in app) and any("min-height:100vh" in b for b in app)
    side = rules(panel, ".sidebar")
    assert any("position:sticky" in b and "top:0" in b and "height:100vh" in b for b in side)
    for name in ("panel.css", "office-mobile.css", "point.css", "point2.css", "office2.css", "mypoint.css", "topbar.css", "bell.css"):
        text = re.sub(r"/\*.*?\*/", "", css(name), flags=re.S)
        for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", text):
            if any(s.strip().endswith((".main", ".app")) for s in sel.split(",")):
                assert not re.search(r"overflow(-y)?:(auto|scroll)", body), (name, sel)
    js = (STATIC / "app.js").read_text(encoding="utf-8") + (STATIC / "notify.js").read_text(encoding="utf-8")
    assert "/(auto|scroll)/.test(getComputedStyle(main)" not in js and "function mainBox()" not in js
    assert 'window.addEventListener("scroll", headsLater' in js               # шапки таблиц следят за прокруткой окна


WRAP = re.compile(r"overflow-x:\s*auto|overflow:\s*auto|table-wrap|table-x|pt-scroll|ads-wrap|entity-list|-scroll")


def _box_before(text: str, pos: int) -> str:
    """The tag right before a <table> (Jinja tags between skipped): its own box, if any."""
    tail = text[max(0, pos - 400):pos]
    while True:
        tail = tail.rstrip()
        if tail.endswith("%}") and "{%" in tail:
            tail = tail[:tail.rindex("{%")]
        else:
            break
    return tail[tail.rfind("<"):] if "<" in tail else tail


def test_a_wide_table_scrolls_sideways_in_its_own_box_not_the_window():
    # одна прокрутка (2026-11-28): .main больше не листает вбок, поэтому таблица шире экрана листается в своей обёртке,
    # а не сдвигает всё окно с меню. Таблица товаров окна заказа (.owin-items) — во всю ширину колонки, на телефоне блоками.
    panel = css("panel.css")
    assert any("overflow-x:auto" in b for b in rules(panel, ".table-x"))
    assert ".table-x>.table:not(.table--plain)>thead" in panel
    assert 'querySelectorAll(".table-wrap, .table-x")' in (STATIC / "app.js").read_text(encoding="utf-8")   # шапка липнет и в .table-x
    bare = []
    for path in sorted((PANEL / "templates").rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"<table\b[^>]*>", text):
            if "owin-items" not in m.group(0) and not WRAP.search(_box_before(text, m.start())):
                bare.append("%s:%d" % (path.name, text.count("\n", 0, m.start()) + 1))
    assert not bare, bare
