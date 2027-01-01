"""From rectangles to walls, doors and windows, in metres in the frame of the brief."""

import math
from dataclasses import dataclass, field

import numpy as np
from shapely.geometry import LineString, Point, Polygon, box

from .brief import Brief
from .search import Layout, Search, clear

NIB = 0.1  # wall left beside a door in a corner
WAY = 1.2  # an open way between a passage and a living room, at most
GLASS = (0.6, 2.4)  # width of one window


class Misfit(ValueError):
    """This layout cannot be drawn. There are others."""


@dataclass
class Gate:
    """A door, or an open way without one."""

    a: tuple[float, float]
    b: tuple[float, float]
    into: str  # the room the door opens into
    out: str
    hinge: str = ""  # "a" or "b"
    open: bool = False
    inset: float = 0.0  # from a crossing wall's centre line to its clear face

    @property
    def middle(self) -> tuple[float, float]:
        return (self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2


@dataclass
class Glass:
    a: tuple[float, float]
    b: tuple[float, float]
    room: str
    old: int = -1  # which window of today it was, -1 for a new one


@dataclass
class Made:
    rooms: dict[str, Polygon]
    kinds: dict[str, str]
    walls: list[tuple[tuple, tuple]]  # middle lines, open ways left out
    gates: list[Gate]
    glass: list[Glass]
    gone: list[int] = field(default_factory=list)  # windows of today that go


def _point(axis: int, p: float, t: float) -> tuple[float, float]:
    return (t, p) if axis == 0 else (p, t)


def make(s: Search, found: Layout) -> Made:
    b, half = s.b, s.b.wall / 2
    rooms = clear(s, found)
    names = [_name(b, r, n, found, rooms) for n, r in enumerate(found.rooms)]
    kinds = {n: "passage" for n in rooms} | {q.name: q.kind for q in b.needs}
    gates, taken = [], []
    whole = s.shell.whole.buffer(-0.02, join_style="mitre")
    for i, j in found.links:  # from the side of the front door into the room behind
        axis, p, lo, hi = _shared(found.boxes[i], found.boxes[j])
        if names[i] == names[j]:
            continue
        lo, hi = _inside(whole, axis, p, lo, hi)
        lo, hi = lo + half, hi - half
        if hi - lo < b.door(kinds[names[j]]) + 0.05:
            raise Misfit("There is no room for a door.")
        free = kinds[names[i]] in ("passage", "living") and kinds[names[j]] in (
            "passage", "living")
        if free and hi - lo < WAY + 0.4:  # the whole end of a passage
            gate = Gate(_point(axis, p, lo - half), _point(axis, p, hi + half), names[j],
                        names[i], open=True, inset=half)
            gates.append(gate)
            taken.append(gate.middle)
            continue
        wide = WAY if free else b.door(kinds[names[j]])
        spots = [lo + NIB, hi - NIB - wide, (lo + hi - wide) / 2]
        spots = [min(max(t, lo + 0.02), max(hi - 0.02 - wide, lo + 0.02)) for t in spots]

        def near(t, axis=axis, p=p, wide=wide, spots=spots):
            at = _point(axis, p, t + wide / 2)
            return sum(max(1.0 - math.dist(at, q), 0) for q in taken) + 0.02 * math.dist(
                at, taken[0] if taken else at) + 0.05 * (t == spots[2])

        t = min(spots, key=near)
        gate = Gate(_point(axis, p, t), _point(axis, p, t + wide), names[j], names[i],
                    "a" if t - lo <= hi - t - wide else "b", free)
        gates.append(gate)
        taken.append(gate.middle)
    walls = _walls(s, found, names, gates)
    glass, gone = _windows(s, rooms, kinds)
    return Made(rooms, kinds, walls, gates, glass, gone)


def _name(b: Brief, r: int, n: int, found: Layout, rooms: dict) -> str:
    if r >= 0:
        return b.needs[r].name
    x0, y0, x1, y1 = found.boxes[n]
    spot = box(x0, y0, x1, y1)
    lanes = [k for k in rooms if k.startswith("Passage") and k not in {q.name for q in b.needs}]
    return max(lanes, key=lambda k: rooms[k].intersection(spot).area, default="Passage")


def _shared(a: tuple, b: tuple) -> tuple[int, float, float, float]:
    """The wall between two boxes: the axis it runs along, where, from and to."""
    if min(abs(a[0] - b[2]), abs(a[2] - b[0])) < 1e-6:
        p = a[0] if abs(a[0] - b[2]) < 1e-6 else a[2]
        return 1, p, max(a[1], b[1]), min(a[3], b[3])
    p = a[1] if abs(a[1] - b[3]) < 1e-6 else a[3]
    return 0, p, max(a[0], b[0]), min(a[2], b[2])


def _inside(whole, axis: int, p: float, lo: float, hi: float) -> tuple[float, float]:
    """The longest piece of a wall that lies on this floor."""
    line = LineString([_point(axis, p, lo), _point(axis, p, hi)]).intersection(whole)
    parts = [q for q in getattr(line, "geoms", [line]) if q.length > 0.6]
    if not parts:
        raise Misfit("There is no wall for a door.")
    x = np.array(max(parts, key=lambda q: q.length).coords)[:, axis]
    return float(x.min()), float(x.max())


def _walls(s: Search, found: Layout, names: list[str], gates: list[Gate]) -> list[tuple]:
    whole = s.shell.whole.buffer(-0.02, join_style="mitre")  # at its edge stand the outer walls
    lines: dict[tuple, list] = {}
    for i, a in enumerate(found.boxes):
        for j in range(i):
            c = found.boxes[j]
            if names[i] == names[j]:
                continue
            touch = min(abs(a[0] - c[2]), abs(a[2] - c[0])) < 1e-6 or min(
                abs(a[1] - c[3]), abs(a[3] - c[1])) < 1e-6
            if not touch:
                continue
            axis, p, lo, hi = _shared(a, c)
            if hi - lo > 0.01:
                lines.setdefault((axis, round(p, 5)), []).append((lo, hi))
    out = []
    for (axis, p), spans in lines.items():
        spans.sort()
        joined = [list(spans[0])]
        for lo, hi in spans[1:]:
            if lo <= joined[-1][1] + 0.02:
                joined[-1][1] = max(hi, joined[-1][1])
            else:
                joined.append([lo, hi])
        for lo, hi in joined:
            line = LineString([_point(axis, p, lo), _point(axis, p, hi)]).intersection(whole)
            for part in getattr(line, "geoms", [line]):
                if part.length < 0.05:
                    continue
                x = np.array(part.coords)[:, axis]
                out += _without(axis, p, float(x.min()), float(x.max()), gates)
    return out


def _without(axis: int, p: float, lo: float, hi: float, gates: list[Gate]) -> list[tuple]:
    """A wall in pieces beside the open ways in it."""
    out, start = [], lo
    ways = sorted(sorted((g.a[axis], g.b[axis])) for g in gates if g.open
                  and abs(g.a[1 - axis] - p) < 1e-4 and abs(g.b[1 - axis] - p) < 1e-4)
    for a, b in ways:
        if b <= start or a >= hi:
            continue
        if a - start > 0.05:
            out.append((_point(axis, p, start), _point(axis, p, a)))
        start = b
    if hi - start > 0.05:
        out.append((_point(axis, p, start), _point(axis, p, hi)))
    return out


def _windows(s: Search, rooms: dict, kinds: dict) -> tuple[list[Glass], list[int]]:
    """The windows of today that still fit stay, others move aside; what is missing is added."""
    b = s.b
    out: list[Glass] = []
    gone = []
    runs = {name: _runs(b, shape) for name, shape in rooms.items()}
    busy = [LineString(p) for p, _ in b.ports] + [b.entrance]

    def occupied(axis, p):
        spans = [sorted((g.a[axis], g.b[axis])) for g in out if abs(
            g.a[1 - axis] - p) < 0.08 and abs(g.b[1 - axis] - p) < 0.08]
        for line in busy:
            c = np.array(line.coords)
            if np.abs(c[:, 1 - axis] - p).max() < 0.08:
                spans.append([c[:, axis].min(), c[:, axis].max()])
        return spans

    moved = []  # these take the place that the others leave
    for n, w in enumerate(b.windows):
        (x0, y0), (x1, y1) = w.coords[0], w.coords[-1]
        axis = 0 if abs(x1 - x0) >= abs(y1 - y0) else 1
        p = (w.coords[0][1 - axis] + w.coords[-1][1 - axis]) / 2
        lo, hi = sorted((w.coords[0][axis], w.coords[-1][axis]))
        best = None
        for name, own in runs.items():
            for a, q, u, v in own:
                if a == axis and abs(q - p) < 0.08:
                    run = min(hi, v) - max(lo, u)
                    if run > 0.05 and (best is None or run > best[0]):
                        best = run, name, u, v
        if best is None or kinds[best[1]] in ("passage", "store") and not b.fixed:
            gone.append(n)
            continue
        _, name, u, v = best
        if b.fixed:
            if lo < u - 0.005 or hi > v + 0.005:
                raise Misfit("A wall would stand in a window.")
            out.append(Glass(_point(axis, p, lo), _point(axis, p, hi), name, n))
            continue
        wide = min(hi - lo, v - u - 0.1)
        if wide < 0.45 or kinds[name] == "toilet" and hi - lo > 0.95 and not b.fixed:
            gone.append(n)  # a toilet gets a small ventilator below
            continue
        if lo < u + 0.05 or hi > v - 0.05:
            moved.append((n, name, axis, p, u, v, lo, wide))
            continue
        at = lo
        out.append(Glass(_point(axis, p, at), _point(axis, p, at + wide), name, n))
    for n, name, axis, p, u, v, lo, wide in moved:
        full = sorted(occupied(axis, p))
        spots, start = [], u + 0.05
        for a, c in [*full, (v + 0.05, v)]:
            if min(a - 0.1, v - 0.05) - start >= wide - 1e-9:
                spots.append(min(max(lo, start), min(a - 0.1, v - 0.05) - wide))
            start = max(start, c + 0.1)
        if not spots:
            gone.append(n)
            continue
        at = min(spots, key=lambda t, lo=lo: abs(t - lo))
        out.append(Glass(_point(axis, p, at), _point(axis, p, at + wide), name, n))
    if b.fixed:
        if gone:
            raise Misfit("A window would have to go.")
        return out, gone
    for q in b.needs:
        if not q.sky:
            continue
        have = sum(math.dist(g.a, g.b) for g in out if g.room == q.name)
        want = 0.6 if q.kind == "toilet" else max(rooms[q.name].area * b.share / b.tall, 0.9)
        if q.kind == "toilet" and have > 0.4:
            continue
        while have < want - 0.05:
            spots = []
            for a, p, u, v in runs[q.name]:
                full = occupied(a, p)
                start = u + 0.1
                full = [q for q in full if q[0] < v and q[1] > u]  # not those of the next room
                for lo, hi in [*sorted(full), [v + 0.05, v]]:
                    lo = min(lo, v + 0.05)
                    if lo - 0.15 - start > GLASS[0] - 0.01:
                        spots.append((lo - 0.15 - start, a, p, start))
                    start = max(start, hi + 0.15)
            if not spots:
                break
            size, a, p, start = max(spots)
            wide = min(max(math.ceil((want - have) / 0.05 - 1e-6) * 0.05, GLASS[0]), GLASS[1], size)
            t = start + (size - wide) / 2
            out.append(Glass(_point(a, p, t), _point(a, p, t + wide), q.name))
            have += wide
    return out, gone


def _runs(b: Brief, room: Polygon) -> list[tuple[int, float, float, float]]:
    """Where this room touches an outer wall that may have a window."""
    out = []
    near = room.buffer(0.03)
    for line in b.sky:
        part = line.intersection(near)
        for q in getattr(part, "geoms", [part]):
            if q.geom_type != "LineString" or q.length < 0.5:
                continue
            c = np.array(q.coords)
            axis = int(np.ptp(c[:, 1]) > np.ptp(c[:, 0]))
            out.append((axis, float(c[:, 1 - axis].mean()), float(c[:, axis].min()),
                        float(c[:, axis].max())))
    return out


def leaf(g: Gate, room: Polygon) -> tuple[Point, Polygon]:
    """The hinge and the floor that the open door sweeps, inside its room."""
    a, b = np.array(g.a), np.array(g.b)
    hinge, tip = (a, b) if g.hinge != "b" else (b, a)
    d = tip - hinge
    n = np.array([-d[1], d[0]])
    middle = (a + b) / 2
    if room.distance(Point(middle - n / 2)) < room.distance(Point(middle + n / 2)):
        n = -n
    arc = [hinge + d * math.cos(t) + n * math.sin(t) for t in np.linspace(0, math.pi / 2, 9)]
    return Point(hinge), Polygon([hinge, *arc])
