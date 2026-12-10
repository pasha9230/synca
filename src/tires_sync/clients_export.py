"""«CRM → Клиенты» as a file («Выгрузить», export_any, the owner 2026-12-10): every client of the list's filters and search (all the pages),
the newest first. The office's list only (a point has its own part of a client, never exported here). No money in it. Read only."""
from __future__ import annotations

from typing import Iterable, List

from . import clients, export_any
from .export_any import OFFICE, Field

CHUNK = 500


def spec(conn) -> export_any.Spec:
    from . import custom_fields
    own = [Field("cf%d" % f["id"], f["name"], OFFICE, 20) for f in custom_fields.export_columns(conn, "client")]
    base = [Field("id", "№ клиента", OFFICE, 10), Field("name", "Имя", OFFICE, 24), Field("phone", "Телефон", OFFICE, 18),
            Field("phones", "Все телефоны", OFFICE, 30), Field("orders", "Заказов", OFFICE, 9), Field("chats", "Чатов", OFFICE, 8),
            Field("calls", "Звонков", OFFICE, 8), Field("car", "Машина", OFFICE, 24), Field("tags", "Теги", OFFICE, 24),
            Field("first", "Появился", OFFICE, 17), Field("origin", "Откуда", OFFICE, 18), Field("last", "Последнее касание", OFFICE, 17)]
    return export_any.Spec("clients", "Клиенты", base + own,
                           default=("id", "name", "phone", "orders", "chats", "calls", "car", "tags", "last"), filename="clients")


def _moment(value) -> str:
    value = str(value or "")
    return "%s.%s.%s %s" % (value[8:10], value[5:7], value[:4], value[11:16]) if len(value) >= 16 else value


def rows(conn, ids: List[int], fields) -> Iterable[dict]:
    keys = {f.key for f in fields}
    first = clients.first_touch(conn) if keys & {"first", "origin"} else {}
    origins = dict(clients.origin_options(conn)) if "origin" in keys else {}
    own = [k for k in keys if k.startswith("cf")]
    from . import custom_fields
    own_values = custom_fields.export_values(conn, "client", ids) if own else {}
    for start in range(0, len(ids), CHUNK):
        part = ids[start:start + CHUNK]
        phones = {}
        if "phones" in keys:
            for client_id, phone in conn.execute("SELECT client_id, phone FROM client_phone WHERE client_id IN (%s) ORDER BY phone"
                                                 % ",".join("?" * len(part)), part):
                phones.setdefault(client_id, []).append(phone)
        for r in clients._describe(conn, part):
            at, origin = first.get(r["id"], ("", ""))
            row = {"id": r["id"], "name": r["name"], "phone": r["phone"] or "", "phones": ", ".join(phones.get(r["id"], [])),
                   "orders": r["orders"], "chats": r["chats"], "calls": r["calls"], "car": r["car"], "tags": ", ".join(r["tags"]),
                   "first": _moment(at), "origin": origins.get(origin, origin), "last": _moment(r["last"])}
            for k in own:
                row[k] = own_values.get(r["id"], {}).get(int(k[2:]), "")
            yield row
