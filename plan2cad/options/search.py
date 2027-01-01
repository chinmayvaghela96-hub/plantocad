"""Searches layouts: the floor is cut in two again and again until every room has its piece.

Such a cutting always fills the whole floor without gaps, whatever its outline, and one cut moves
all that hangs on it. A search by small random changes (a population search) looks for cuttings
where every room can be reached, has its area, its width and its window; what the user finds
important decides between those.
"""

import math
import random
import time
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Polygon, box

from ..model import DrawingError
from .brief import WAYS, Brief

TINY = 1e-6
NEAR = 0.15  # walls this close to each other are brought into one line
KINDS = ("bed", "living", "work", "kitchen", "toilet", "store", "passage")
MOST = 80.0  # metres: the search keeps tables of the whole flat in memory
GOALS = ("area", "light", "air", "privacy", "circulation", "cost")


class Shell:
    """The outline as an area sum over a grid: the area in any rectangle at once."""

    def __init__(self, b: Brief):
        if b.outline.is_empty or not b.outline.is_valid:
            raise DrawingError("Choose a closed, valid outline for the flat.")
        if isinstance(b.wall, bool) or not isinstance(b.wall, (int, float)) or not (
                0 < b.wall <= MOST):
            raise DrawingError("Give a positive wall thickness that fits the flat.")
        half = b.wall / 2
        self.half = half
        self.whole = b.outline.buffer(half, join_style="mitre")
        x0, y0, x1, y1 = self.whole.bounds
        if max(x1 - x0, y1 - y0) > MOST:
            raise DrawingError(f"This flat is {max(x1 - x0, y1 - y0):.0f} m long. Is the size of "
                               "the plan right? Layouts are made for flats of up to "
                               f"{MOST:.0f} m.")
        x, y = (np.unique(v) for v in shapely.get_coordinates(self.whole).T)
        square = _square(self.whole)
        if not square:  # slanted walls: a fine grid does it
            x0, y0, x1, y1 = self.whole.bounds
            x, y = np.arange(x0, x1 + 0.05, 0.05), np.arange(y0, y1 + 0.05, 0.05)
        shapely.prepare(self.whole)
        gx, gy = np.meshgrid((x[1:] + x[:-1]) / 2, (y[1:] + y[:-1]) / 2)
        inside = shapely.contains_xy(self.whole, gx, gy) * np.outer(np.diff(y), np.diff(x))
        total = np.zeros((len(y), len(x)))
        total[1:, 1:] = inside.cumsum(0).cumsum(1)
        self.x, self.y, self.total = x.tolist(), y.tolist(), total.tolist()
        self.box = (self.x[0], self.y[0], self.x[-1], self.y[-1])
        self.solid = square
        corners = shapely.get_coordinates(self.whole) if square else np.empty((0, 2))
        self.stops = tuple(sorted(set(np.round(corners[:, k], 4).tolist())) for k in (0, 1))
        self.sky = [_side(s, half) for s in b.sky]
        self.windows = [_side(s, half) for s in b.windows]
        self.outside = [_side(s, half) for _, s in b.outside]
        self.ports = [(*_side(p, half), kinds) for p, kinds in b.ports]
        self.entrance = _side(b.entrance, half)
        # The old middle lines, so that a cut can fall on a wall that is there.
        self.walls = [_side(w, half) for w in b.walls]
        self.columns = [c.bounds for c in b.columns]

    def _at(self, places: list[float], v: float) -> tuple[int, float]:
        i = bisect_right(places, v) - 1
        if i > len(places) - 2:
            return len(places) - 2, 1.0
        if i < 0:
            return 0, 0.0
        return i, (v - places[i]) / (places[i + 1] - places[i])

    def area(self, x0, y0, x1, y1) -> float:
        (i, u), (k, w) = self._at(self.x, x0), self._at(self.x, x1)
        out = 0.0
        for y, sign in ((y1, 1.0), (y0, -1.0)):
            j, v = self._at(self.y, y)
            low, high = self.total[j], self.total[j + 1]
            right = (low[k] * (1 - w) + low[k + 1] * w) * (1 - v) + (
                high[k] * (1 - w) + high[k + 1] * w) * v
            left = (low[i] * (1 - u) + low[i + 1] * u) * (1 - v) + (
                high[i] * (1 - u) + high[i + 1] * u) * v
            out += sign * (right - left)
        return out

    def tight(self, b: tuple) -> tuple:
        """The smallest box round the floor in this box."""
        x0, y0, x1, y1 = b
        for x in self.x:
            if x0 < x < x1 and self.area(x0, y0, x, y1) < 1e-4:
                x0 = x
        for x in reversed(self.x):
            if x0 < x < x1 and self.area(x, y0, x1, y1) < 1e-4:
                x1 = x
        for y in self.y:
            if y0 < y < y1 and self.area(x0, y0, x1, y) < 1e-4:
                y0 = y
        for y in reversed(self.y):
            if y0 < y < y1 and self.area(x0, y, x1, y1) < 1e-4:
                y1 = y
        return x0, y0, x1, y1


def _square(shape: Polygon) -> bool:
    if shape.geom_type != "Polygon":
        return False
    return all((np.abs(np.diff(np.array(r.coords), axis=0)).min(1) < 0.002).all()
               for r in (shape.exterior, *shape.interiors))


def _side(line, half: float) -> tuple[int, float, float, float]:
    """A stretch along the outline: its axis, where it lies, and from where to where."""
    (x0, y0, x1, y1) = line.bounds
    if x1 - x0 >= y1 - y0:
        return 0, (y0 + y1) / 2, x0, x1
    return 1, (x0 + x1) / 2, y0, y1


@dataclass
class Layout:
    """A found layout. ``boxes``: a rectangle for every room, between the middles of walls."""

    boxes: list[tuple]
    rooms: list[int]  # which need each box is for, -1 for a passage
    cost: float
    faults: float
    links: list[tuple[int, int]] = field(default_factory=list)
    shapes: dict[str, Polygon] = field(default_factory=dict)


class Search:
    def __init__(self, b: Brief, goals: dict[str, float] | None = None, seed: int = 1):
        self.b, self.shell = b, Shell(b)
        if any(isinstance(n.area, bool) or not isinstance(n.area, (float, int))
               or not 0 < n.area < math.inf for n in b.needs):
            raise DrawingError("Give a positive area in square metres for each room.")
        self.goals = {g: 1.0 for g in GOALS} | (goals or {})
        self.random = random.Random(seed)
        self.n = len(b.needs)
        self.kind = [n.kind for n in b.needs]
        self.to = [next((k for k, o in enumerate(b.needs) if o.name == n.to), -1)
                   for n in b.needs]
        # Areas between the middles of walls, for rooms of a usual shape.
        w = b.wall
        self.gross = [n.area + w * 2.1 * math.sqrt(max(n.area, 0.5)) + w * w for n in b.needs]
        self.spare = max(self.shell.whole.area - sum(self.gross), 0.0)
        self.tries = 0

    # ------------------------------------------------------------------ #
    # What a layout is worth
    # ------------------------------------------------------------------ #

    def judge(self, boxes: list[tuple], rooms: list[int]) -> tuple[float, float, list]:
        """Cost, faults (0 when everything that must be is there) and which rooms could have a
        door between them."""
        shell, b, goals = self.shell, self.b, self.goals
        wall, half = b.wall, shell.half
        faults = soft = 0.0
        kinds = [self.kind[r] if r >= 0 else "passage" for r in rooms]
        lit = [0.0] * len(boxes)
        ways = [0] * len(boxes)  # directions in which it looks out
        glass = [0.0] * len(boxes)
        start = -1
        solids = []
        for i, (x0, y0, x1, y1) in enumerate(boxes):
            r = rooms[i]
            w, h = x1 - x0 - wall, y1 - y0 - wall
            real = shell.area(x0, y0, x1, y1)
            solid = real / max((x1 - x0) * (y1 - y0), TINY)
            solids.append(solid)
            if solid < 0.999:  # part of the box is outside: the clear size of what is left
                own = shell.tight(boxes[i])
                w, h = own[2] - own[0] - wall, own[3] - own[1] - wall
                solid = real / max((own[2] - own[0]) * (own[3] - own[1]), TINY)
                if solid < 0.999:
                    w, h = self._clear(own, w, h)
            short, long = (w, h) if w < h else (h, w)
            looks = 0
            for axis, p, s, e in shell.sky:
                if axis == 0:
                    if y0 - half < p < y1 + half:
                        run = min(e, x1 - half) - max(s, x0 + half)
                        if run > 0.55:
                            lit[i] += run
                            looks |= 1 if p > (y0 + y1) / 2 else 2
                elif x0 - half < p < x1 + half:
                    run = min(e, y1 - half) - max(s, y0 + half)
                    if run > 0.55:
                        lit[i] += run
                        looks |= 4 if p > (x0 + x1) / 2 else 8
            ways[i] = looks
            if b.fixed:
                for axis, p, s, e in shell.windows:
                    lo, hi, u, v = (y0, y1, x0, x1) if axis == 0 else (x0, x1, y0, y1)
                    if lo - half < p < hi + half:
                        run = min(e, v - half) - max(s, u + half)
                        if run > 0.02:
                            glass[i] += run
                            if run < e - s - 0.02:  # a wall would stand in the window
                                faults += 0.4
            axis, p, s, e = shell.entrance
            at = (s + e) / 2
            lo, hi, u, v = (y0, y1, x0, x1) if axis == 0 else (x0, x1, y0, y1)
            if lo - half - 0.02 < p < hi + half + 0.02 and u < at < v:
                start = i
                if s < u + half - 0.03 or e > v - half + 0.03:
                    faults += 0.5
            if r < 0:
                if short < 0.98:
                    faults += 1 + (1 - short)
                soft += 0.05 + 0.02 * long
                continue
            need = b.needs[r]
            net = real - wall * (w + h) - wall * wall if solid > 0.999 else real * (
                1 - 1.1 * wall / max(short, 0.3))
            if net < need.least:
                faults += 0.3 + 2 * (1 - net / need.least)
            if short < need.wide:
                faults += 0.3 + 2 * (1 - short / need.wide)
            off = net / need.area - 1
            if need.kind == "toilet":
                off = max(abs(off) - 0.15, 0)
            soft += goals["area"] * (6 * off * off if off < 0 else 2.2 * off * off)
            if off < -0.22:
                faults += -off - 0.22 + 0.05
            aspect = long / max(short, 0.1)
            most = 2.6 if need.kind in ("toilet", "kitchen", "store") else 2.0
            if aspect > most:
                soft += 0.6 * (aspect - most)
            if need.kind != "living":
                soft += 2 * max(0.95 - solid, 0)
                if solid < 0.7:
                    faults += 0.7 - solid
            elif solid < 0.85:
                soft += 1.5 * (0.85 - solid)
                if solid < 0.55:
                    faults += 0.55 - solid
            if need.sky:
                got = glass[i] if b.fixed else lit[i]
                if need.kind == "toilet":
                    if got < 0.5:
                        soft += 0.35 * goals["air"]
                elif got < (0.55 if b.fixed else 1.0):
                    faults += 1.0
                else:
                    want = net * b.share / b.tall
                    if got < want:
                        soft += 0.8 * goals["light"] * (1 - got / want)
                    if looks in (1, 2, 4, 8):
                        soft += 0.06 * goals["air"]
                    soft += 0.03 * goals["light"] * max(0, long - 5 if got else 0)
        for axis, p, s, e, may in shell.ports:  # doors that stay
            at, good = (s + e) / 2, False
            for i, (x0, y0, x1, y1) in enumerate(boxes):
                lo, hi, u, v = (y0, y1, x0, x1) if axis == 0 else (x0, x1, y0, y1)
                if lo - half - 0.02 < p < hi + half + 0.02 and u < at < v:
                    good = kinds[i] in may and s > u + half - 0.03 and e < v - half + 0.03
                    break
            if not good:
                faults += 0.7
        if start < 0 or kinds[start] not in WAYS:
            faults += 1.0 if start >= 0 else 1.5
            if start < 0:
                start = 0
        self.cut_off = [s < 0.999 for s in solids]
        links, more = self._links(boxes, rooms, kinds, start)
        faults += more[0]
        soft += more[1]
        for c in shell.columns:  # a column in the middle of a room
            soft += 0.25 * min(self._loose(c, box_) for box_ in boxes)
        if goals["cost"]:
            soft += goals["cost"] * self._cost(boxes, rooms, kinds)
        return 10 * faults + soft, faults, links

    def _clear(self, b: tuple, w: float, h: float) -> tuple[float, float]:
        """Clear size of a box that the outline cuts, in the two directions through its best
        places."""
        shell = self.shell
        x0, y0, x1, y1 = b
        wide = (shell.area(x0, y0, x1, y1)) / max(y1 - y0, TINY)
        high = (shell.area(x0, y0, x1, y1)) / max(x1 - x0, TINY)
        return min(w, wide - self.b.wall), min(h, high - self.b.wall)

    def _loose(self, c: tuple, b: tuple) -> float:
        x, y = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
        if not (b[0] < x < b[2] and b[1] < y < b[3]):
            return 9.0
        return min(x - b[0], b[2] - x, y - b[1], b[3] - y, 1.0)

    def _links(self, boxes, rooms, kinds, start) -> tuple[list, tuple[float, float]]:
        half, wall, goals = self.shell.half, self.b.wall, self.goals
        count = len(boxes)
        near: list[list[tuple[int, float]]] = [[] for _ in range(count)]
        for i in range(count):
            a = boxes[i]
            for j in range(i):
                b = boxes[j]
                if abs(a[0] - b[2]) < TINY or abs(a[2] - b[0]) < TINY:
                    lo, hi = max(a[1], b[1]), min(a[3], b[3])
                    run = hi - lo
                    if run > 0.8 and (self.cut_off[i] or self.cut_off[j]):  # inside the flat only
                        p = a[0] if abs(a[0] - b[2]) < TINY else a[2]
                        run = min(self.shell.area(p - 0.1, lo, p, hi),
                                  self.shell.area(p, lo, p + 0.1, hi)) / 0.1
                elif abs(a[1] - b[3]) < TINY or abs(a[3] - b[1]) < TINY:
                    lo, hi = max(a[0], b[0]), min(a[2], b[2])
                    run = hi - lo
                    if run > 0.8 and (self.cut_off[i] or self.cut_off[j]):
                        p = a[1] if abs(a[1] - b[3]) < TINY else a[3]
                        run = min(self.shell.area(lo, p - 0.1, hi, p),
                                  self.shell.area(lo, p, hi, p + 0.1)) / 0.1
                else:
                    continue
                run -= wall
                if run > 0.8:
                    near[i].append((j, run))
                    near[j].append((i, run))
        faults = soft = 0.0
        # From the front door through passages and living rooms.
        reached, todo, steps = {start}, [start], {start: 0}
        links = []
        spine = ("passage",)
        while todo:
            i = todo.pop(0)
            for j, run in sorted(near[i], key=lambda q: (kinds[q[0]] not in spine, -q[1])):
                if j in reached or kinds[j] not in WAYS or run < 0.95:
                    continue
                reached.add(j)
                steps[j] = steps[i] + 1
                links.append((i, j))
                todo.append(j)
        leads = set(reached)
        for i, k in enumerate(kinds):
            if i in reached:
                continue
            if k in WAYS:
                faults += 1.0
                continue
            r = rooms[i]
            wide = self.b.door(k) + 0.1
            if r >= 0 and self.to[r] >= 0:
                host = next((n for n, q in enumerate(rooms) if q == self.to[r]), -1)
                if any(j == host and run > wide for j, run in near[i]):
                    links.append((host, i))
                else:
                    faults += 0.8
                continue
            doors = [(j, run) for j, run in near[i] if j in leads and run > wide]
            if not doors:
                if k == "store" and any(kinds[j] == "kitchen" and run > wide
                                        for j, run in near[i]):
                    links.append((next(j for j, _ in near[i] if kinds[j] == "kitchen"), i))
                    continue
                faults += 1.0
                continue
            if k in ("bed", "toilet"):  # better from a passage than from the living room
                j = min(doors, key=lambda q: (kinds[q[0]] != "passage", steps[q[0]]))[0]
                if kinds[j] != "passage":
                    soft += goals["privacy"] * (0.22 if k == "bed" else 0.3)
                elif j == start and k == "toilet":
                    soft += goals["privacy"] * 0.08
            else:
                want = "living" if k == "kitchen" else "passage"
                j = min(doors, key=lambda q: (kinds[q[0]] != want, steps[q[0]]))[0]
                if k == "kitchen" and kinds[j] != "living":
                    soft += goals["circulation"] * 0.12
            links.append((j, i))
            soft += 0.03 * goals["circulation"] * steps[j]
        for axis, p, s, e in self.shell.outside:  # a balcony needs a room that leads to it
            for i, (x0, y0, x1, y1) in enumerate(boxes):
                lo, hi, u, v = (y0, y1, x0, x1) if axis == 0 else (x0, x1, y0, y1)
                if lo - half < p < hi + half and min(e, v - half) - max(s, u + half) > 0.8 \
                        and kinds[i] in ("living", "bed", "kitchen", "work", "passage"):
                    break
            else:
                faults += 0.6
        return links, (faults, soft)

    def _cost(self, boxes, rooms, kinds) -> float:
        """How much has to be built and moved, roughly."""
        new = 0.0
        for x0, y0, x1, y1 in boxes:
            for axis, p, s, e in ((0, y1, x0, x1), (1, x1, y0, y1)):
                at = s
                for u, v in sorted((u, v) for a, q, u, v in self.shell.walls
                                   if a == axis and abs(q - p) < 0.03 and u < e and v > s):
                    new += max(u - at, 0)
                    at = max(at, v)
                new += max(e - at, 0)
        far = 0.0
        if self.b.wet:
            for i, k in enumerate(kinds):
                if k in ("toilet", "kitchen"):
                    x, y = (boxes[i][0] + boxes[i][2]) / 2, (boxes[i][1] + boxes[i][3]) / 2
                    far += min(math.hypot(x - w.centroid.x, y - w.centroid.y) for w in self.b.wet)
        return 0.012 * new + 0.05 * far

    # ------------------------------------------------------------------ #
    # The search
    # ------------------------------------------------------------------ #

    def run(self, seconds: float, rounds: int | None = None) -> list[Layout]:
        """All good layouts that were met, the cheapest first. With ``rounds`` the answer does not
        depend on the speed of the computer."""
        from .evolve import Population

        end = time.perf_counter() + seconds
        if self.n < 2:
            return []
        engine = Population(self)
        if self.n < 5 or self.spare < 4:
            lanes = (0, 1, 2, 1, 0, 2)
        elif self.n == 5:
            lanes = (1, 0, 2, 1, 2, 3)
        else:
            lanes = (1, 2, 2, 1, 3, 0, 2, 3)
        turn = 0
        while time.perf_counter() < end and turn != rounds:
            engine.restart(lanes[turn % len(lanes)])  # with this many passages
            for generation in range(20):
                if time.perf_counter() >= end:
                    break
                engine.advance(generation)
                self.tries += engine.batch
            turn += 1
        out = engine.verified.copy()
        out |= {tuple(f.boxes): f for f in engine.found.values()
                if engine.tested.get(tuple(f.boxes), True)}
        return sorted(out.values(), key=lambda f: f.cost)

    def sign(self, boxes, rooms, links) -> tuple:
        """The arrangement without its sizes: which room lies where."""
        x0, y0, x1, y1 = self.shell.box
        spot = []
        for b, r in zip(boxes, rooms):
            if r >= 0:
                x, y = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                spot.append((self.kind[r], int(3 * (x - x0) / (x1 - x0)),
                             int(3 * (y - y0) / (y1 - y0))))
        return tuple(sorted(spot))


def sound(search: Search, found: Layout) -> bool:
    """The exact look at a layout: every room is one piece, and no part of it is only a neck."""
    whole, half = search.shell.whole, search.shell.half
    if len(found.boxes) != len(found.rooms) or sorted(
            r for r in found.rooms if r >= 0) != list(range(search.n)):
        return False
    for i, (x, y, u, v) in enumerate(found.boxes):
        if any(min(u, c) - max(x, a) > TINY and min(v, d) - max(y, b) > TINY
               for a, b, c, d in found.boxes[:i]):
            return False
    lost = 0.0
    for b, r in zip(found.boxes, found.rooms):
        shape = whole.intersection(box(*b)).buffer(-half, join_style="mitre")
        if r < 0:
            continue
        need = search.b.needs[r]
        parts = [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon"]
        if not parts:
            return False
        room = max(parts, key=lambda p: p.area)
        lost += sum(p.area for p in parts) - room.area
        neck = 0.55 if need.kind == "living" else min(need.wide, 1.8) / 2 - 0.02
        core = room.buffer(-neck, join_style="mitre")
        core = max(shapely.get_parts(core), key=lambda p: p.area, default=Polygon())
        used = core.buffer(neck + 0.01, join_style="mitre").intersection(room).area
        if used < (0.8 if need.kind == "living" else 0.88) * room.area or room.area < need.least:
            return False
    return lost < 0.4


def tidy(search: Search, found: Layout) -> Layout:
    """Walls that nearly meet a corner, a wall of today or each other are moved onto it, as long as
    the layout stays free of faults and does not get much worse."""
    shell = search.shell
    best = found
    for axis in (0, 1):
        fixed = [*shell.stops[axis], *(p for a, p, _, _ in shell.walls if a != axis)]
        values = sorted({v for b in best.boxes for v in (b[axis], b[axis + 2])})
        for v in values:
            now = {w for b in best.boxes for w in (b[axis], b[axis + 2])}
            if v not in now:
                continue
            near = [(abs(p - v), 0, p) for p in fixed if abs(p - v) < NEAR]
            near += [(abs(w - v), 1, w) for w in now if 0 < abs(w - v) < NEAR]
            for off, _, p in sorted(near):
                if off < TINY:
                    break
                boxes = [tuple(p if k % 2 == axis and w == v else w for k, w in enumerate(b))
                         for b in best.boxes]
                if any(b[2] - b[0] < 0.3 or b[3] - b[1] < 0.3 for b in boxes):
                    continue
                cost, faults, links = search.judge(boxes, best.rooms)
                if faults < TINY and cost < best.cost + 0.15:
                    best = Layout(boxes, best.rooms, cost, faults, links)
                    break
    return best


def parted(search: Search, found: Layout, cell: float = 0.25) -> np.ndarray:
    """Which kind of room lies at every place of a grid, to tell how much two layouts differ."""
    x0, y0, x1, y1 = search.shell.box
    gx, gy = np.meshgrid(np.arange(x0, x1, cell) + cell / 2, np.arange(y0, y1, cell) + cell / 2)
    out = np.zeros(gx.shape, int)
    for b, r in zip(found.boxes, found.rooms):
        kind = "passage" if r < 0 else search.kind[r]
        out[(gx > b[0]) & (gx < b[2]) & (gy > b[1]) & (gy < b[3])] = KINDS.index(kind) + 1
    out[~shapely.contains_xy(search.shell.whole, gx, gy)] = 0
    return out


def today(search: Search, cell: float = 0.25) -> np.ndarray:
    x0, y0, x1, y1 = search.shell.box
    gx, gy = np.meshgrid(np.arange(x0, x1, cell) + cell / 2, np.arange(y0, y1, cell) + cell / 2)
    out = np.zeros(gx.shape, int)
    for name, shape in search.b.now.items():
        kind = search.b.kinds[name]
        inside = shapely.contains_xy(shape.buffer(search.shell.half), gx, gy)
        out[inside] = KINDS.index(kind if kind in KINDS else "store") + 1
    out[~shapely.contains_xy(search.shell.whole, gx, gy)] = 0
    return out


def differ(one: np.ndarray, two: np.ndarray) -> float:
    """The share of the floor that is used for something else."""
    floor = (one > 0) & (two > 0)
    return float((one[floor] != two[floor]).mean()) if floor.any() else 0.0


def choose(search: Search, found: list[Layout], count: int = 5, least: float = 0.3,
           fits: Callable[[Layout], bool] | None = None) -> list[Layout]:
    """The best layouts that are really different from today's and from each other. ``fits`` has
    the last word on each."""
    out, maps = [], [today(search)]
    for f in sorted(found, key=lambda q: q.cost)[:600]:
        f = tidy(search, f)
        here = parted(search, f)
        if min(differ(here, m) for m in maps) < least or not sound(search, f):
            continue
        if fits and not fits(f):
            continue
        out.append(f)
        maps.append(here)
        if len(out) == count:
            break
    return out


def clear(search: Search, found: Layout) -> dict[str, Polygon]:
    """The rooms without their walls; passages that touch are one."""
    half, whole = search.shell.half, search.shell.whole
    out, lanes = {}, []
    for b, r in zip(found.boxes, found.rooms):
        if r < 0:
            lanes.append(whole.intersection(box(*b)))
        else:
            shape = whole.intersection(box(*b)).buffer(-half, join_style="mitre")
            out[search.b.needs[r].name] = _largest(shape)
    if lanes:
        joined = shapely.union_all(lanes).buffer(-half, join_style="mitre")
        for n, p in enumerate(sorted((p for p in shapely.get_parts(joined) if p.area > 0.3),
                                     key=lambda p: -p.area)):
            out["Passage" if not n else f"Passage {n + 1}"] = p
    return out


def _largest(shape) -> Polygon:
    parts = [p for p in shapely.get_parts(shape) if p.geom_type == "Polygon"]
    return max(parts, key=lambda p: p.area) if parts else Polygon()
