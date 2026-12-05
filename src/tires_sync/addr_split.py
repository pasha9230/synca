"""«Не повторять адрес позиции на других аккаунтах» (the owner 2026-12-05): one position on two Avito accounts stands at two
different points, each account keeping its own shares of the points.

The switch is per account (account.addr_split, off by default). Among the feed accounts with the switch on the one with the smaller id
keeps its addresses; the next one gives each position a point that the same position (the same goods_id) does not have on the earlier
ones, and fills its own shares from the points left (a small min-cost flow: no repeat first, then the shares, then as few moves as
possible). A point is one place across the accounts by its name on «Адреса» (case, «ё» and spaces aside): the address ids are the
account's own and are never carried to another account. With more such accounts than points a repeat cannot be helped: the point
the fewest earlier accounts have is taken.

Only the address of an ad changes (Decision UPDATE, the Id, the price and the text stay); a position bound by «Распределение по
брендам», an ad of the own point and a held ad (other than «На ОТХ») keep theirs. Switched off: new positions are shared as before,
the ads already moved stay where they are."""
from __future__ import annotations

import dataclasses
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .models import Action, Decision, DecisionSet, PublishedItem, Settings

REPEAT = 100000          # a point the same position has on an earlier account
OVER = 1000              # a position above the share of its point
MOVE = 10                # an ad that changes its address
SLACK = 4                # one position above the rounded shares (±1), for the whole account: cheaper than a move, so a settled feed does not jump
PREVIEW_ROWS = 50


def point_key(name: str) -> str:
    return " ".join((name or "").lower().replace("ё", "е").split())


def enabled(conn, account_id: int) -> bool:
    row = conn.execute("SELECT addr_split FROM account WHERE id = ?", (account_id,)).fetchone()
    return bool(row and row[0])


def set_enabled(conn, account_id: int, on: bool, now: str, author: str) -> None:
    from . import store
    conn.execute("UPDATE account SET addr_split = ? WHERE id = ?", (1 if on else 0, account_id))
    store.write_audit(conn, now, author, "account_addr_split", {"account_id": account_id, "on": bool(on)})
    conn.commit()


def _accounts(conn) -> List[int]:
    """The accounts whose own feed we build (a mirror carries a file as it is), by id."""
    return [r[0] for r in conn.execute(
        "SELECT id FROM account WHERE feed_enabled = 1 AND COALESCE(feed_mode, 'generated') != 'mirror' ORDER BY id")]


def switched(conn) -> List[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM account WHERE addr_split = 1 AND feed_enabled = 1 AND COALESCE(feed_mode, 'generated') != 'mirror' ORDER BY id")]


def keys_of(conn, account_id: int) -> Dict[str, str]:
    """address id -> the point it stands for (by name); an address without a name is a point of its own."""
    rows = conn.execute("SELECT address_id, name FROM avito_address WHERE account_id = ?", (account_id,)).fetchall()
    return {str(r[0]): (point_key(r[1]) or "#%s" % r[0]) for r in rows}


def names_of(conn, account_id: int) -> Dict[str, str]:
    return {str(r[0]): r[1] for r in conn.execute("SELECT address_id, name FROM avito_address WHERE account_id = ?", (account_id,))}


def _published_points(conn, account_id: int) -> Dict[str, str]:
    return {r[0]: r[1] for r in conn.execute(
        "SELECT goods_id, point FROM published_state WHERE account_id = ? AND location = 'supplier'", (account_id,))}


def taken_before(conn, account_id: int, order: Optional[Sequence[int]] = None,
                 points: Optional[Mapping[int, Mapping[str, str]]] = None) -> Dict[str, Counter]:
    """goods_id -> how many earlier switched accounts have it at each point (by key). `points`: account -> {goods_id: address id} in
    place of the published state (the preview)."""
    order = list(switched(conn) if order is None else order)
    taken: Dict[str, Counter] = defaultdict(Counter)
    for other in order:
        if other >= account_id:
            break
        keys = keys_of(conn, other)
        placed = points[other] if points is not None and other in points else _published_points(conn, other)
        for gid, point in placed.items():
            key = keys.get(str(point))
            if key:
                taken[gid][key] += 1
    return taken


def _targets(settings: Settings, total: int) -> Dict[str, int]:
    points = list(settings.point_values)
    if settings.point_mode == "percent":
        whole = sum(settings.point_values.values()) or 1.0
        exact = {p: settings.point_values[p] / whole * total for p in points}
        target = {p: int(exact[p]) for p in points}
        left = total - sum(target.values())
        for p in sorted(points, key=lambda p: (-(exact[p] - target[p]), points.index(p)))[:max(0, left)]:
            target[p] += 1
        return target
    target = {p: int(settings.point_values[p]) for p in points}
    if settings.point_rest is not None and settings.point_rest in target:
        target[settings.point_rest] += max(0, total - sum(target.values()))
    return target


class _Flow:
    """A min-cost flow on a handful of nodes (Bellman-Ford on the residual graph): deterministic, the order of the edges decides ties."""

    def __init__(self, n: int):
        self.graph: List[List[int]] = [[] for _ in range(n)]
        self.to: List[int] = []
        self.cap: List[int] = []
        self.cost: List[int] = []

    def add(self, u: int, v: int, cap: int, cost: int) -> int:
        self.graph[u].append(len(self.to))
        self.to.append(v), self.cap.append(cap), self.cost.append(cost)
        self.graph[v].append(len(self.to))
        self.to.append(u), self.cap.append(0), self.cost.append(-cost)
        return len(self.to) - 2

    def run(self, s: int, t: int) -> None:
        n = len(self.graph)
        while True:
            dist = [None] * n
            back = [-1] * n
            dist[s] = 0
            for _ in range(n):
                changed = False
                for u in range(n):
                    if dist[u] is None:
                        continue
                    for e in self.graph[u]:
                        if self.cap[e] > 0 and (dist[self.to[e]] is None or dist[u] + self.cost[e] < dist[self.to[e]]):
                            dist[self.to[e]] = dist[u] + self.cost[e]
                            back[self.to[e]] = e
                            changed = True
                if not changed:
                    break
            if dist[t] is None:
                return
            push, v = None, t
            while v != s:
                e = back[v]
                push = self.cap[e] if push is None else min(push, self.cap[e])
                v = self.to[e ^ 1]
            v = t
            while v != s:
                e = back[v]
                self.cap[e] -= push
                self.cap[e ^ 1] += push
                v = self.to[e ^ 1]


def assign(items: Mapping[str, Optional[str]], fixed: Mapping[str, int], keys: Mapping[str, str],
           taken: Mapping[str, Counter], settings: Settings) -> Dict[str, str]:
    """{goods_id: current address id or None (a new one)} -> {goods_id: address id}. `fixed`: positions at each point that stay where
    they are (they count in the shares). Every answer is one of this account's own points (settings.point_values)."""
    points = list(settings.point_values)
    if not points or not items:
        return {gid: cur for gid, cur in items.items() if cur}
    total = len(items) + sum(int(fixed.get(p, 0)) for p in points)
    target = _targets(settings, total)

    def costs(gid: str, cur: Optional[str]) -> Tuple[int, ...]:
        seen = taken.get(gid) or {}
        return tuple(REPEAT * seen.get(keys.get(p, "#" + p), 0) + (0 if cur is None or p == cur else MOVE) for p in points)

    groups: Dict[Tuple, List[str]] = defaultdict(list)
    for gid in sorted(items):
        cur = items[gid] if items[gid] in settings.point_values else None
        groups[(costs(gid, cur), cur or "")].append(gid)
    order = sorted(groups)
    s, t = 0, 1
    point_node = {p: 2 + i for i, p in enumerate(points)}
    group_node = {g: 2 + len(points) + i for i, g in enumerate(order)}
    slack = 2 + len(points) + len(order)                            # one position above a share in all: the others are at most one below
    flow = _Flow(3 + len(points) + len(order))
    edges: Dict[Tuple, Dict[str, int]] = {}
    for g in order:
        flow.add(s, group_node[g], len(groups[g]), 0)
        edges[g] = {p: flow.add(group_node[g], point_node[p], len(groups[g]), g[0][i]) for i, p in enumerate(points)}
    for p in points:
        room = max(0, target[p] - int(fixed.get(p, 0)))
        flow.add(point_node[p], t, room, 0)
        flow.add(point_node[p], slack, 1, 0)
        flow.add(point_node[p], t, total, OVER)
    flow.add(slack, t, 1, SLACK)
    flow.run(s, t)
    result: Dict[str, str] = {}
    for g in order:
        gids = list(groups[g])
        cur = g[1]
        share = {p: flow.cap[edges[g][p] ^ 1] for p in points}
        if cur:                                                     # the ones that stay first: the same positions keep their address
            for gid in gids[:share.get(cur, 0)]:
                result[gid] = cur
            gids = gids[share.get(cur, 0):]
        for p in points:
            if p == cur:
                continue
            for gid in gids[:share[p]]:
                result[gid] = p
            gids = gids[share[p]:]
    return result


def _movable(d: Decision, pub: Optional[PublishedItem], settings: Settings, bound: Set[str]) -> bool:
    if d.goods_id in bound or d.point not in settings.point_values:
        return False
    if pub is not None and pub.location != "supplier":
        return False
    if d.action in (Action.KEEP, Action.UPDATE, Action.PUBLISH):
        return True
    return d.action is Action.HOLD and d.reason.startswith("oth:") and pub is not None   # a held ad of «На ОТХ»: the address is put on it


def apply(conn, account_id: int, ds: DecisionSet, published: Mapping[str, PublishedItem], settings: Settings,
          bound: Iterable[str] = ()) -> DecisionSet:
    """The decisions of the account with the addresses of the switch (nothing changes while it is off or no earlier account has it)."""
    if not settings.point_values or not enabled(conn, account_id):
        return ds
    taken = taken_before(conn, account_id)
    if not taken:
        return ds
    bound = set(bound)
    items: Dict[str, Optional[str]] = {}
    fixed: Counter = Counter()
    for d in ds.decisions:
        pub = published.get(d.goods_id)
        if d.action not in (Action.KEEP, Action.UPDATE, Action.PUBLISH, Action.HOLD) or (pub is not None and pub.location != "supplier"):
            continue
        if _movable(d, pub, settings, bound):
            items[d.goods_id] = None if d.action is Action.PUBLISH else d.point
        elif d.point in settings.point_values:
            fixed[d.point] += 1
    new = assign(items, fixed, keys_of(conn, account_id), taken, settings)
    out = []
    for d in ds.decisions:
        point = new.get(d.goods_id)
        if point is None or point == d.point or d.goods_id not in items:
            out.append(d)
        elif d.action is Action.KEEP:
            out.append(dataclasses.replace(d, action=Action.UPDATE, point=point,
                                           reason=d.reason if d.reason.startswith("oth:") else "point_changed"))
        else:
            out.append(dataclasses.replace(d, point=point))
    return DecisionSet(out, ds.guard_tripped)


def preview(conn, account_id: int, settings_of) -> dict:
    """For the tab «Адреса»: how many positions of the account have the address they have on another account now, and what turning
    the switch on would change, judged on the published feeds (`settings_of(account_id)` -> its effective settings). The accounts
    after this one that have the switch on follow it, as the cycle would make them."""
    accounts = _accounts(conn)
    keys = {a: keys_of(conn, a) for a in accounts}
    placed = {a: _published_points(conn, a) for a in accounts}
    mine = placed.get(account_id, {})
    same = 0
    for gid, point in mine.items():
        key = keys.get(account_id, {}).get(str(point))
        if key and any(keys[o].get(str(placed[o].get(gid))) == key for o in accounts if o != account_id and gid in placed[o]):
            same += 1
    on = [a for a in accounts if a == account_id or a in set(switched(conn))]
    after = dict(placed)
    changes: Dict[int, List[Tuple[str, str, str]]] = {}
    for a in on:
        settings = settings_of(a)
        if not settings.point_values:
            continue
        items = {gid: point for gid, point in after[a].items() if point in settings.point_values}
        taken = taken_before(conn, a, order=on, points=after)
        if not taken:
            continue
        new = assign(items, Counter(), keys[a], taken, settings)
        moved = sorted((gid, items[gid], p) for gid, p in new.items() if p != items[gid])
        if moved:
            changes[a] = moved
            after[a] = dict(after[a], **{gid: p for gid, _old, p in moved})
    names = names_of(conn, account_id)
    moved = changes.get(account_id, [])
    by_point = Counter((names.get(old, old), names.get(new, new)) for _gid, old, new in moved)
    others = [{"account_id": a, "count": len(rows)} for a, rows in sorted(changes.items()) if a != account_id]
    earlier = [a for a in on if a < account_id]
    return {"on": enabled(conn, account_id), "same": same, "total": len(mine), "moves": len(moved),
            "by_point": [{"old": o, "new": n, "count": c} for (o, n), c in sorted(by_point.items(), key=lambda x: (-x[1], x[0]))],
            "rows": [{"goods_id": g, "old": names.get(o, o), "new": names.get(n, n)} for g, o, n in moved[:PREVIEW_ROWS]],
            "others": others, "first": not earlier, "points": len(keys.get(account_id, {})),
            "accounts_on": len([a for a in on if a != account_id]) + 1}
