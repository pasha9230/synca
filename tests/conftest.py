import pytest

from tires_sync import decide


@pytest.fixture
def morning_wait(monkeypatch):
    """The wait for the morning refill is off (owner's decision of 2026-10-14); the tests of the wait itself switch it on."""
    monkeypatch.setattr(decide, "WAIT_FOR_MORNING_REFILL", True)


@pytest.fixture(autouse=True)
def reliability_unbound(monkeypatch):
    """No test shares the breaker of another (a panel or a command binds its base), and the repeats of the outside calls do not sleep."""
    from tires_sync import reliability
    reliability.unbind()
    monkeypatch.setattr(reliability, "default_sleep", lambda seconds: None)
    yield
    reliability.unbind()


@pytest.fixture(autouse=True)
def general_ezh_of_the_module(request, monkeypatch):
    """«ЕЖ для всех товаров» (calc_terms, the owner 2026-12-24) counts 10 % from 27.11 on any position without a term of its own. A module
    with `GENERAL_EZH = False` (the tests of the Dashboard and of the points' expense, written on the figures of the positions without a
    term before that rule, about other things) runs without it, as the owner's 0 % would."""
    if getattr(request.module, "GENERAL_EZH", True) is False:
        from tires_sync import calc_terms
        monkeypatch.setattr(calc_terms, "GENERAL_SEED", dict(calc_terms.GENERAL_SEED, pct=0.0))


@pytest.fixture(autouse=True)
def orders_on_oth_the_old_way(request, monkeypatch):
    """The owner 2026-11-10: a move of a client's order to «На ОТХ» cancels it and makes a record of storage (oth_storage). The orders that stood
    on «На ОТХ» before live on as they were: the tests written for them put an order there the old way and guard those ways (there is no
    other way to make such an order now: production always splits, no switch). A module with `OTH_SPLIT = True` (tests/test_oth_storage.py
    and the tests of the new ways) runs as production does."""
    from tires_sync import oth_storage
    monkeypatch.setattr(oth_storage, "SPLIT", bool(getattr(request.module, "OTH_SPLIT", False)))


@pytest.fixture(autouse=True)
def webmim_address_without_dns(monkeypatch):
    """The tests never ask DNS: the address of WebMIM in a form counts as public. tests/test_tails2_panel.py checks the real check."""
    from tires_sync.panel import routes_connections
    monkeypatch.setattr(routes_connections, "public_address", lambda url: True)


@pytest.fixture(autouse=True)
def secondary_accounts_have_their_cabinet_phone(monkeypatch):
    """In production an account other than the first publishes only with the phone of its own cabinet (recorded by «Проверить подключение»).
    The tests that build several accounts get that phone at creation, unless a test asks for an account without one (`bare_accounts`)."""
    from tires_sync import connections
    original = connections.create_account

    def create(conn, name, now, author, *args, **kwargs):
        account_id = original(conn, name, now, author, *args, **kwargs)
        if account_id != connections.PRIMARY_ACCOUNT and not getattr(create, "bare", False):
            connections.set_avito_identity(conn, account_id, None, name, "7900%07d" % (1000000 + account_id))
        if account_id != connections.PRIMARY_ACCOUNT and not getattr(create, "bare", False) and not getattr(create, "no_address", False):
            connections.save_addresses(                                    # ...and an address of its own: the general one belongs to the primary account (feed-check rule «address»)
                conn, account_id, "percent", None,
                [{"name": name, "address_id": str(7000000 + account_id), "enabled": True, "share": 100, "address_text": ""}], now, author)
        return account_id
    monkeypatch.setattr(connections, "create_account", create)
    return create


@pytest.fixture
def bare_accounts(secondary_accounts_have_their_cabinet_phone):
    secondary_accounts_have_their_cabinet_phone.bare = True
    yield
    secondary_accounts_have_their_cabinet_phone.bare = False


@pytest.fixture
def no_own_address(secondary_accounts_have_their_cabinet_phone):
    """A test of an account that has the cabinet phone but no address of its own (it would carry the primary's address)."""
    secondary_accounts_have_their_cabinet_phone.no_address = True
    yield
    secondary_accounts_have_their_cabinet_phone.no_address = False


@pytest.fixture
def telegram_for_everything(monkeypatch):
    """The setting of critical.py off: everything goes to Telegram, as before 2026-11-06. For the tests of the mechanics of the sending
    (repeats, routes, failures), which stay in that mode; the rule «only the critical» is tested in test_critical.py."""
    from tires_sync import critical
    monkeypatch.setattr(critical, "TELEGRAM_ONLY_CRITICAL", False)

@pytest.fixture(autouse=True, scope="session")
def panel_routes_imported_first():
    """The routes of the panel are imported by the first app of a worker (panel.create_app) and take `local_iso` of routes_orders by name
    (`from .routes_orders import local_iso`). A test that patches routes_orders.local_iso before its first make_app made those modules keep
    the fake clock for every later test of the worker (CI 2026-12-07: «Удалить пустые заказы», the call button of the site). Imported here
    once, before any test, they bind the real clock."""
    import importlib
    import pkgutil
    from tires_sync import panel
    for module in pkgutil.iter_modules(panel.__path__):
        if module.name.startswith("routes"):
            importlib.import_module("tires_sync.panel." + module.name)
