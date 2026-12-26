"""The figures of one layout. Today's plan and every alternative go through the same measuring, on
the finished drawing as it is read back."""

import heapq
import math
from dataclasses import asdict, dataclass, field, replace

import numpy as np
from shapely.geometry import Point, Polygon

from ..site import comply
from ..site.rooms import Opening, Plan, Room
from .brief import WAYS

TURN = 1.5  # a wheelchair turns in a circle of this size (NBC 2016 Part 3, Annex B)


@dataclass
class Place:
    """One room of the flat with what it is used for."""

    name: str
    kind: str
    room: Room


@dataclass
class Figures:
    usable: float = 0.0  # rooms without passages, square metres
    passage: float = 0.0
    lit: int = 0  # rooms with enough window
    need_light: int = 0
    light: float = 0.0  # window to floor of the darkest room that needs light, as a share
    through: int = 0  # rooms that air can blow through: windows on two sides
    open_beds: int = 0  # bed rooms and toilets with their door in a living room
    walk: float = 0.0  # from the front door to the rooms, on average
    farthest: float = 0.0
    door: float = 0.0  # narrowest door
    way: float | None = None  # narrowest passage
    turn: int = 0  # rooms where a wheelchair can turn
    rooms: int = 0
    breaks: list[str] = field(default_factory=list)  # rules that are not kept
    kept: int = 0
    built: float = 0.0  # metres of wall
    pulled: float = 0.0
    pipes: float = 0.0  # how far the farthest toilet or kitchen moves

    def to_dict(self) -> dict:
        return asdict(self)


def figures(plan: Plan, places: list[Place], front: Opening | None, wish: comply.Wish,
            wet: list[Polygon] = ()) -> Figures:
    out = Figures(rooms=len(places))
    behind = comply.Behind(plan)
    local = comply.rules.PLACES[wish.place].kind == "gujarat"
    share = 1 / 7 if local else 1 / 10
    mine = {id(p.room): p for p in places}
    by = {id(o): [p for p in places if any(x is o for x in p.room.openings)]
          for p in places for o in p.room.openings}
    dark = []
    for p in places:
        area = p.room.shape.area
        if p.kind == "passage":
            out.passage += area
            wide = comply._wide(p.room.shape)
            out.way = wide if out.way is None else min(out.way, wide)
        else:
            out.usable += area
        out.turn += comply._wide(p.room.shape) >= TURN
        sides = _outward(p.room, behind)
        out.through += len({n for n, _ in sides}) > 1
        if p.kind in ("bed", "living", "work", "kitchen"):
            out.need_light += 1
            has = comply._light_of(p.room, wish, [o for _, o in sides], local) / area
            out.lit += has >= share - 0.002
            dark.append(has)
        if p.kind in ("bed", "toilet"):
            beyond = {q.kind for o in p.room.openings if o.kind == "door"
                      for q in by[id(o)] if q is not p}
            out.open_beds += bool(beyond) and "living" in beyond and "passage" not in beyond and (
                "bed" not in beyond)
    out.light = min(dark, default=0.0)
    doors = [o.width for p in places for o in p.room.openings if o.kind == "door"]
    out.door = min(doors, default=0.0)
    far = _walks(plan, places, front)
    if far:
        out.walk, out.farthest = float(np.mean(far)), max(far)
    # The rules look at a room for what it is used for now, not at the word that stood in it.
    used = {id(p.room): p.kind for p in places}
    judged = replace(plan, rooms=[replace(r, kind=used.get(id(r), r.kind)) for r in plan.rooms])
    issues, out.kept, _ = comply.check(judged, wish)
    names = {id(p.room): p.room.name for p in mine.values()}
    out.breaks = [i.text for i in issues if i.room in names.values()]
    for p in places:
        if p.kind in ("toilet", "kitchen") and wet:
            c = p.room.shape.centroid
            out.pipes = max(out.pipes, min(c.distance(w.centroid) for w in wet))
    return out


def _outward(room: Room, behind: comply.Behind) -> list[tuple[tuple, Opening]]:
    """The windows to the open air, with the direction each looks in."""
    out = []
    for o in room.openings:
        if o.kind != "window":
            continue
        c = o.shape.centroid
        best = None
        for n, (p, d, length) in enumerate(room.sides):
            t = float(np.subtract((c.x, c.y), p) @ d)
            off = abs(float(np.subtract((c.x, c.y), p) @ np.array([-d[1], d[0]])))
            if -0.1 < t < length + 0.1 and off < 0.5 and (best is None or off < best[0]):
                best = off, n, t, d
        if best and behind.at(room, best[1], best[2] - o.width / 2, best[2] + o.width / 2) == "s":
            d = best[3]
            out.append(((round(float(d[0])), round(float(d[1]))), o))
    return out


def _walks(plan: Plan, places: list[Place], front: Opening | None) -> list[float]:
    """Metres from the front door to the door of every room, from door to door."""
    if front is None:
        return []
    gates: list[tuple[Point, list[int]]] = []
    for n, p in enumerate(places):
        for o in p.room.openings:
            if o.kind == "door":
                gates.append((o.shape.centroid, [n]))
    for i, a in enumerate(places):  # open ways between rooms
        for j in range(i):
            b = places[j]
            if a.kind in WAYS and b.kind in WAYS and a.room.shape.distance(b.room.shape) < 0.35:
                near = a.room.shape.buffer(0.2).intersection(b.room.shape.buffer(0.2))
                free = near.difference(plan.filled.buffer(0.01))
                if free.area > 0.05:
                    gates.append((free.representative_point(), [i, j]))
    if front.kind == "way":  # a gap without a door
        gates.append((front.shape.centroid, [n for n, p in enumerate(places)
                                             if p.room.shape.distance(front.shape) < 0.05]))
    joined: list[tuple[Point, set[int]]] = []
    for at, own in gates:
        for q, rooms in joined:
            if q.distance(at) < 0.05:
                rooms |= set(own)
                break
        else:
            joined.append((at, set(own)))
    start = min(range(len(joined)), default=None,
                key=lambda k: joined[k][0].distance(front.shape.centroid))
    if start is None or joined[start][0].distance(front.shape.centroid) > 0.3:
        return []
    far = {start: 0.0}
    todo = [(0.0, start)]
    while todo:
        d, k = heapq.heappop(todo)
        if d > far.get(k, math.inf):
            continue
        for m, (at, rooms) in enumerate(joined):
            if m != k and rooms & joined[k][1]:
                new = d + joined[k][0].distance(at)
                if new < far.get(m, math.inf):
                    far[m] = new
                    heapq.heappush(todo, (new, m))
    out = []
    for n, p in enumerate(places):
        own = [far[k] for k in far if n in joined[k][1]]
        if own and p.kind != "passage":
            out.append(min(own))
    return out
