"""Parking for a level: lanes, car spaces, two-wheelers and a ramp around columns and cores.

Lanes run in parallel, joined by one to three lanes across. For every direction of the outline and
every place of the cross lanes, the best set of lanes is found exactly by dynamic programming over
their position. The layouts are then drawn out, and the one with most cars that can reach the gate
stays. Sizes are those of Gujarat's CGDCR 2017, section 21.2.
"""

import math
from bisect import bisect_right
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
import shapely.ops
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient

from ..cad_export import _Solid
from ..model import DrawingError
from . import land, rooms, rules
from .drawing import INK, Drawing

LONG = 6.0  # a space along the lane, with room to steer in
NARROW = 3.0  # lane with spaces on one side only
BIKE, BIKE_LONG, BIKE_LANE = 0.9, 2.0, 2.0
PAIR = 8.4  # two spaces of 3.6 m for disabled people that share 1.2 m between them
ALONE = 4.8  # one such space with its own 1.2 m, where columns leave no room for two
LOADING = (10.0, 5.0)
SLOPE, FLAT = 7.0, 4.5  # ramp 1:7, level piece at its end
COLUMN = 2.5  # square metres; anything bigger is a stair, a lift or a room
DEAD = 25.0  # a lane longer than this should not end at a wall
SLACK = 1e-3
GROUND, BASEMENT, INSIDE = "ground", "basement", "inside"
COLORS = {"OUTLINE": 7, "LANE": 8, "CAR SPACES": 5, "CARS": 8, "ACCESSIBLE": 5, "BIKES": 3,
          "LOADING": 30, "COLUMNS": 1, "RAMP": 6, "DIMENSIONS": 8, "TEXT": 7}
_SOLID = {"col", "pill", "stair", "lift", "core", "shaft", "duct", "wall", "tank", "elev"}
_SKIP = {"park", "car", "vehic", "text", "dim", "furn", "arrow", "mark", "lane", "title", "anno"}


@dataclass
class Wish:
    level: str = GROUND
    use: str = "flats"  # flats, shops or other
    built: float = 0.0  # FSI area in use, for the parking the rules ask for
    plot: float = 0.0
    bikes: int = 0  # wanted; 0 uses what is left over
    roads: tuple[int, ...] = (1,)  # sides, counted from 1
    every: float = 0.0  # distance of typed columns
    column: float = 0.45
    rise: float = 3.5
    wide: float = 2.5
    long: float = 5.5
    lane: float = 5.5


@dataclass(frozen=True)
class Lane:
    """A rectangle along x ("h") or y ("v") of the turned plan: lo-hi across it, a-b along it."""
    way: str
    lo: float
    hi: float
    a: float
    b: float

    def shape(self) -> Polygon:
        return _box(self.way, self.lo, self.hi, self.a, self.b)


@dataclass
class Row:
    lane: Lane
    up: bool  # it lies on the higher side of the lane
    deep: float
    unit: float
    a: float
    b: float
    items: list = field(default_factory=list)  # (kind, length) besides plain cars

    @property
    def cars(self) -> int:
        return int((self.b - self.a - sum(w for _, w in self.items)) / self.unit + 1e-6)

    @property
    def band(self) -> tuple[float, float]:
        return (self.lane.hi, self.lane.hi + self.deep) if self.up else (
            self.lane.lo - self.deep, self.lane.lo)

    def shape(self) -> Polygon:
        used = self.cars * self.unit + sum(w for _, w in self.items)
        return _box(self.lane.way, *self.band, self.a, self.a + used)


@dataclass
class Found:
    turn: float
    lanes: list[Lane]
    drive: shapely.Geometry
    gate: LineString
    rows: list[Row]
    frame: "_Frame"
    roads: list[tuple]  # rectangles of the lanes
    bikes: list[Row] = field(default_factory=list)

    @property
    def cars(self) -> int:
        return sum(r.cars for r in self.rows)

    def leftover(self) -> None:
        """Two-wheelers wherever a lane passes and no car stands."""
        used, self.bikes = [*self.roads, *(r.shape().bounds for r in self.rows)], []
        for k in self.lanes:
            for up in (False, True):
                more = self.frame._row(used, k, up, BIKE_LONG, BIKE)
                self.bikes += more
                used += [r.shape().bounds for r in more]


def _box(way: str, lo, hi, a, b) -> Polygon:
    return box(a, lo, b, hi) if way == "h" else box(lo, a, hi, b)


def _free(blocks: list, a: float, b: float) -> list[tuple[float, float]]:
    out = []
    for s, e in sorted(blocks):
        if s > a + SLACK:
            out.append((a, min(s, b)))
        a = max(a, e)
        if a >= b:
            return out
    if b > a + SLACK:
        out.append((a, b))
    return out


def _cross(one: list, two: list) -> list[tuple[float, float]]:
    return [(max(a, c), min(b, d)) for a, b in one for c, d in two
            if min(b, d) - max(a, c) > SLACK]


def _bands(solid, way: str, los, high: float, a: float, b: float) -> list[list]:
    """For bands of a height at many places: the pieces along them that nothing stands in."""
    los = np.asarray(los, float)
    lo, hi = los + SLACK, los + high - SLACK
    one = np.ones(len(los))
    boxes = shapely.box(a * one, lo, b * one, hi) if way == "h" else shapely.box(
        lo, a * one, hi, b * one)
    parts, index = shapely.get_parts(shapely.intersection(boxes, solid), return_index=True)
    keep = shapely.area(parts) > 1e-7
    edges, index = shapely.bounds(parts[keep]), index[keep]
    pick = (0, 2) if way == "h" else (1, 3)
    blocks: list[list] = [[] for _ in los]
    for i, e in zip(index, edges[:, pick]):
        blocks[i].append((e[0], e[1]))
    return [_free(k, a, b) for k in blocks]


# --------------------------------------------------------------------------- #
# The search
# --------------------------------------------------------------------------- #


class _Frame:
    """The plan turned so that the lanes run along x, with what fits at every height."""

    def __init__(self, outline, solids, side, platform, turn: float, wish: Wish, step: float):
        def turned(g):
            return affinity.rotate(g, -turn, origin=(0, 0))

        self.turn, self.wish = turn, wish
        self.seen: dict[tuple, list] = {}
        self.outline, self.side = turned(outline), turned(side)
        self.platform = turned(platform) if platform is not None else None
        self.x0, self.y0, self.x1, self.y1 = self.outline.bounds
        around_it = box(self.x0 - 50, self.y0 - 50, self.x1 + 50, self.y1 + 50)
        self.solid = shapely.union_all([around_it.difference(self.outline),
                                        *(turned(s) for s in solids)])
        shapely.prepare(self.solid)
        self.free = self.outline.difference(self.solid)
        high = self.y1 - self.y0
        up = np.arange(0, high - NARROW + SLACK, step)
        self.at = np.unique(np.round([*(self.y0 + up), *(self.y1 - NARROW - up),
                                      *(self.y1 - wish.lane - up)], 4))
        self.at = self.at[self.at >= self.y0 - SLACK]
        self.table = {}
        for wide, deeps in ((wish.lane, (wish.long, wish.wide)), (NARROW, (wish.wide,))):
            lanes = self._look(self.at, wide)
            for deep in deeps:
                for up_side in (False, True):
                    bays = self._look(self.at + wide if up_side else self.at - deep, deep)
                    self.table[wide, deep, up_side] = [_cross(k, b) for k, b in zip(lanes, bays)]
            self.table[wide] = lanes

    def _look(self, los, high):
        return _bands(self.solid, "h", los, high, self.x0, self.x1)

    def crossings(self) -> list[tuple[float, ...]]:
        """Places for the lanes across: none, one, or several."""
        lane, deep, flat = self.wish.lane, self.wish.long, self.wish.wide
        x0, x1 = self.x0, self.x1
        wide = x1 - x0
        raw = {x0, x0 + deep, x0 + flat, x1 - lane, x1 - lane - deep, x1 - lane - flat,
               *(x0 + wide * s - lane / 2 for s in (0.25, 0.4, 0.5, 0.6, 0.75))}
        if self.platform is not None:
            px0, _, px1, _ = self.platform.bounds
            raw |= {px0, px1 - lane}
        raw = [x for x in raw if x0 - SLACK <= x <= x1 - lane + SLACK]
        if not raw:
            return [()]
        near = np.arange(-3, 3.01, 0.5)
        good = {}
        for x in raw:  # beside a column, not over it
            tries = [t for t in (x + near[np.argsort(np.abs(near), kind="stable")])
                     if x0 - SLACK <= t <= x1 - lane + SLACK]
            spans = [max((b - a for a, b in k), default=0) for k in _bands(
                self.solid, "v", tries, lane, self.y0, self.y1)]
            best = max(range(len(tries)), key=lambda i: round(spans[i], 1))
            good[x] = round(tries[best], 3)
        ones = sorted(set(good.values()))
        out = [(), *((x,) for x in ones)]
        ends = [(good[a], good[b]) for a, b in (
            (x0, x1 - lane), (x0 + deep, x1 - lane - deep)) if a in good and b in good]
        out += [e for e in ends if e[1] - e[0] > lane + 2 * deep]
        if wide > 70:
            mid = good.get(x0 + wide * 0.5 - lane / 2)
            out += [(a, mid, b) for a, b in ends if mid is not None and b - a > 4 * lane]
        return list(dict.fromkeys(out))

    def _spans(self, cross) -> list[tuple[float, float, float, float]]:
        """How far each lane across is free: x from and to, y from and to."""
        found = _bands(self.solid, "v", cross, self.wish.lane, self.y0, self.y1) if cross else []
        return [(x, x + self.wish.lane, *max(k, key=lambda s: s[1] - s[0]))
                for x, k in zip(cross, found) if k]

    def _joined(self, y: float, wide: float, pieces: list, spans: list) -> list:
        """The parts of a lane that meet a lane across. A narrow one must lead on at both ends."""
        need = 2 if wide == NARROW else 1
        return [p for p in pieces if sum(
            p[0] <= s[0] + SLACK and p[1] >= s[1] - SLACK and s[2] <= y + SLACK
            and s[3] >= y + wide - SLACK for s in spans) >= need]

    def lanes(self, cross: tuple[float, ...], gate: bool = False) -> list[tuple]:
        """The best set of lanes for these cross lanes: (place, width, below, above).

        With ``gate`` one of them must come to the ramp or to the entrance side.
        """
        w = self.wish
        spans = self._spans(cross)
        shut = [(s[0], s[1]) for s in spans]
        jobs = []
        for wide, deeps in ((w.lane, (0, w.wide, w.long)), (NARROW, (0, w.wide))):
            for i, y in enumerate(self.at):
                y = float(y)
                pieces = self.table[wide][i]
                if cross:
                    pieces = self._joined(y, wide, pieces, spans)
                if not pieces:
                    continue
                fits = {}
                for deep in deeps[1:]:
                    unit = w.wide if deep == w.long else LONG
                    for up in (False, True):
                        n = 0
                        for a, b in _cross(self.table[wide, deep, up][i], pieces):
                            for c, d in _free([s for s in shut if s[1] > a and s[0] < b], a, b):
                                n += int((d - c) / unit + 1e-6)
                        fits[deep, up] = n
                for low in deeps:
                    for high in deeps:
                        if wide == NARROW and low and high:
                            continue
                        n = fits.get((low, False), 0) + fits.get((high, True), 0)
                        if n:
                            jobs.append((y + wide + high, y - low, n - 0.01, (y, wide, low, high)))
        if not jobs:
            return []
        if not cross:  # one lane only, it must lie at the gate
            return [j[3] for j in sorted(jobs, key=lambda j: -j[2]) if self._at_gate(j[3])][:1]
        jobs.sort(key=lambda j: j[0])
        # best[n][1]: with the first n jobs, one of the chosen lanes lies at the gate.
        ends, best, back = [j[0] for j in jobs], [(0.0, -math.inf)], [(None, None)]
        there: dict[tuple, bool] = {}
        for n, (_, start, value, what) in enumerate(jobs):
            k = bisect_right(ends, start + SLACK, 0, n)
            if gate and what[:2] not in there:
                there[what[:2]] = self._at_gate(what, spans)
            here = gate and there[what[:2]]
            takes = [(best[k][0] + value, 0)] * (not here), [(best[k][1] + value, 1)] + (
                [(best[k][0] + value, 0)] if here else [])
            new, how = list(best[-1]), [None, None]
            for state, options in enumerate(takes):
                for total, before in options:
                    if total > new[state]:
                        new[state], how[state] = total, (k, before)
            best.append(tuple(new))
            back.append(tuple(how))
        out, n, state = [], len(jobs), int(gate)
        if best[n][state] == -math.inf:
            return []
        while n:
            if back[n][state]:
                out.append(jobs[n - 1][3])
                n, state = back[n][state]
            else:
                n -= 1
        return out[::-1]

    def _at_gate(self, lane, spans=None) -> bool:
        y, wide, *_ = lane
        if self.platform is not None:
            pieces = self.table[wide][int(np.argmin(np.abs(self.at - y)))]
            if spans:
                pieces = self._joined(y, wide, pieces, spans)
            foot = self.platform.buffer(SLACK, join_style="mitre")
            return any(box(a, y, b, y + wide).intersection(foot).area > 2 * SLACK
                       for a, b in pieces)
        zone = box(self.x0 - 1, y - 0.05, self.x1 + 1, y + wide + 0.05)
        return self.side.intersection(zone).length >= wide - 0.02

    # -- drawing one layout out -- #

    def finish(self, cross: tuple[float, ...], picked: list[tuple]) -> Found | None:
        if not picked:
            return None
        aisles, spans = [], self._spans(cross)
        for y, wide, *_ in picked:
            pieces = self.table[wide][int(np.argmin(np.abs(self.at - y)))]
            for a, b in self._joined(y, wide, pieces, spans) if cross else pieces:
                aisles.append(Lane("h", y, y + wide, a, b))
        lanes = [*aisles]
        for x, x2, low, high in spans:  # from the first to the last lane that it meets
            met = [k for k in aisles if k.a <= x + SLACK and k.b >= x2 - SLACK
                   and k.lo >= low - SLACK and k.hi <= high + SLACK]
            if met:
                lanes.append(Lane("v", x, x2, min(k.lo for k in met), max(k.hi for k in met)))
        best = None
        for way_in in self._ways_in(lanes):
            made = self._fill(*way_in)
            if made and (best is None or _score(made) > _score(best)):
                best = made
        return best

    def _touch(self, shape) -> shapely.Geometry:
        """Where a lane opens to the entrance side."""
        parts = shapely.get_parts(shapely.line_merge(
            self.side.intersection(shape.buffer(0.03, join_style="mitre"))))
        return max(parts, key=lambda p: p.length, default=LineString())

    def _ways_in(self, lanes: list[Lane]):
        """The same lanes with their way to the gate: as they are, or one of them made longer."""
        drive = [k.shape() for k in lanes]
        if self.platform is not None:
            around_it = self.platform.buffer(SLACK, join_style="mitre")
            if any(k.intersection(around_it).area > SLACK * 2 for k in drive):
                yield lanes, [*drive, self.platform], None
            return
        found = 0
        for n, k in enumerate(lanes):
            wide = k.hi - k.lo
            if len(lanes) > 1 and wide < self.wish.lane - SLACK:
                continue  # the gate serves all lanes, so two cars must pass in it
            ends = (self.x0, self.x1) if k.way == "h" else (self.y0, self.y1)
            reach = _box(k.way, k.lo + SLACK, k.hi - SLACK, *ends).intersection(self.free)
            here = [p for p in shapely.get_parts(reach) if p.intersection(drive[n]).area > 0.01]
            for piece in here:
                if self._touch(piece).length < wide - 0.05:
                    continue
                ends = piece.bounds[0::2] if k.way == "h" else piece.bounds[1::2]
                longer = [(ends[0], k.b), (k.a, ends[1])] if k.way == "v" else [(ends[0], ends[1])]
                for a, b in longer:
                    shape = piece.intersection(_box(k.way, k.lo - 1, k.hi + 1, a, b))
                    gate = self._touch(shape)
                    if gate.length < wide - 0.05:
                        continue
                    # Along the road the gate is only as wide as the lane that comes to it.
                    half = (wide if gate.length > 1.5 * wide else gate.length - 0.06) / 2
                    gate = shapely.ops.substring(gate, gate.length / 2 - half,
                                                 gate.length / 2 + half)
                    solid = _free_span(self.solid, k, a, b)
                    new = [*lanes[:n], replace(k, a=solid[0], b=solid[1]), *lanes[n + 1:]]
                    yield new, [*(d for i, d in enumerate(drive) if i != n), shape], gate
                    found += 1
                    if found >= 6:
                        return

    def _fill(self, lanes, shapes, gate) -> Found | None:
        drive = shapely.union_all(shapes)
        inner = [p for p in shapely.get_parts(drive.buffer(-NARROW / 2 + 0.05)) if p.area > 0]
        if not inner:
            return None
        start = gate.interpolate(0.5, normalized=True) if gate is not None else \
            self.platform.centroid
        home = min(inner, key=lambda p: p.distance(start))
        lanes = [k for k in lanes if k.shape().buffer(-NARROW / 2 + 0.1).intersects(home)]
        if not lanes:
            return None
        rects = [k.shape() for k in lanes]
        more = drive.difference(shapely.union_all(rects).buffer(SLACK, join_style="mitre"))
        roads = [p.bounds for p in (*rects, *shapely.get_parts(more)) if p.area > 1e-4]
        best = None
        for first in ("h", "v"):
            order = sorted(lanes, key=lambda k: (k.way != first, k.lo))
            rows, used, single = [], list(roads), {}
            for deep, unit in ((self.wish.long, self.wish.wide), (self.wish.wide, LONG)):
                for k in order:
                    tight = k.hi - k.lo < self.wish.lane - SLACK
                    if tight and deep == self.wish.long:
                        continue
                    sides = [self._row(used, k, up, deep, unit) for up in (False, True)]
                    if tight:  # a narrow lane has cars on one side only
                        sides = [max(sides, key=lambda s: sum(r.cars for r in s))]
                        if single.get(k):
                            continue
                        single[k] = True
                    for side in sides:
                        rows += side
                        used += [r.shape().bounds for r in side]
            made = Found(self.turn, lanes, drive, gate, rows, self, roads)
            if best is None or made.cars > best.cars:
                best = made
            if not any(k.way == "v" for k in lanes):
                break
        best.leftover()
        return best

    def _row(self, used, k: Lane, up: bool, deep: float, unit: float) -> list[Row]:
        lo = k.hi if up else k.lo - deep
        key = k.way, round(lo, 4), deep
        if key not in self.seen:
            ends = (self.x0, self.x1) if k.way == "h" else (self.y0, self.y1)
            self.seen[key] = _bands(self.solid, k.way, [lo], deep, *ends)[0]
        pieces = _cross(self.seen[key], [(k.a, k.b)])
        i, j = (0, 1) if k.way == "h" else (1, 0)  # along, across
        shut = [(b[i], b[i + 2]) for b in used
                if b[j] < lo + deep - SLACK and b[j + 2] > lo + SLACK]
        pieces = [q for p in pieces for q in _free([s for s in shut if s[1] > p[0]], *p)]
        return [r for r in (Row(k, up, deep, unit, a, b) for a, b in pieces) if r.cars]


def _free_span(solid, k: Lane, a: float, b: float) -> tuple[float, float]:
    pieces = _bands(solid, k.way, [k.lo], k.hi - k.lo, a, b)[0]
    return max(pieces, key=lambda p: p[1] - p[0], default=(k.a, k.b))


def _score(f: Found) -> tuple:
    """Cars first. A layout with long dead ends must bring 4% more of them."""
    cars = f.cars * (0.96 if _dead_end(f) > DEAD else 1.0)
    return cars, sum(r.cars for r in f.bikes), -f.drive.area


def _turns(outline: Polygon, most: int = 2) -> list[float]:
    """The main directions of the outline, each also turned by 90 degrees."""
    found: list[list[float]] = []
    for s in sorted(land.sides(outline), key=lambda s: -LineString(s).length):
        d = s[-1] - s[0]
        way = math.degrees(math.atan2(d[1], d[0])) % 90
        near = next((f for f in found if min(abs(f[0] - way), 90 - abs(f[0] - way)) < 3), None)
        if near:
            near[1] += LineString(s).length
        else:
            found.append([way, LineString(s).length])
    found.sort(key=lambda f: -f[1])
    return [t for way, _ in found[:most] for t in (way, way + 90)]


def search(outline: Polygon, solids: list, side: LineString, wish: Wish, platform=None,
           quick: bool = False) -> Found | None:
    size = max(np.ptp(np.array(outline.exterior.coords), axis=0))
    step = 0.5 if quick or size > 90 else 0.25
    best = None
    for turn in _turns(outline, 1 if quick else 2):
        frame = _Frame(outline, solids, side, platform, turn, wish, step)
        for cross in frame.crossings():
            made = frame.finish(cross, frame.lanes(cross))
            tries = [made]
            if cross and (made is None or platform is not None):
                tries.append(frame.finish(cross, frame.lanes(cross, True)))
            for made in tries:
                if made and (best is None or _score(made) > _score(best)):
                    best = made
    return best


# --------------------------------------------------------------------------- #
# Ramp, wide spaces, loading, two-wheelers
# --------------------------------------------------------------------------- #


@dataclass
class Ramp:
    shape: Polygon
    platform: Polygon
    wide: float
    line: LineString  # the way down
    side: int
    first: bool  # it starts at the side that was picked


def ramps(outline: Polygon, solids: list, wish: Wish) -> list[Ramp]:
    """Places for a straight ramp along a wall, those from the road side first."""
    wide = NARROW if round(outline.area, 7) <= 750 else 6.0
    long = wish.rise * SLOPE
    sides = land.sides(outline)
    # Columns can still move, stairs and lifts not.
    stand = shapely.union_all([s for s in solids if s.area > COLUMN])
    room = outline.buffer(0.02)
    picked = {i - 1 for i in wish.roads}
    out = []
    for i in sorted(range(len(sides)), key=lambda i: i not in picked):
        a, b = sides[i][0], sides[i][-1]
        size = float(np.hypot(*(b - a)))
        if size < wide:
            continue
        d, inward = (b - a) / size, -land.facing(sides[i])
        for start in (0.0, size - wide):
            p, q = a + d * start, a + d * (start + wide)
            ramp, foot, whole = (Polygon([p + inward * lo, q + inward * lo, q + inward * hi,
                                          p + inward * hi])
                                 for lo, hi in ((0, long), (long, long + FLAT), (0, long + FLAT)))
            if room.covers(whole) and whole.intersection(stand).area < 1e-8:
                mid = p + d * wide / 2
                out.append(Ramp(ramp, foot, wide, LineString([mid, mid + inward * long]), i + 1,
                                i in picked))
    return out


def _with(solids: list, ramp: Ramp) -> list:
    """What stands on the level once the ramp is there. The ramp is the last."""
    whole = shapely.union_all([ramp.shape, ramp.platform])
    return [*(s for s in solids if s.intersection(whole).area < 0.001), ramp.shape]


def _spend(rows: list[Row], kind: str, length: float, deep: float, near) -> Row | None:
    """Put something else in the row where it costs the fewest cars, near to a point."""
    best = None
    for r in rows:
        left = r.b - r.a - sum(w for _, w in r.items)
        if r.deep < deep - SLACK or r.unit == LONG or left < length - SLACK:
            continue
        r.items.append((kind, length))
        after, takes = r.cars, r.shape()
        r.items.pop()
        cost = (r.cars - after, near(r))
        if (best is None or cost < best[0]) and not any(
                o is not r and takes.intersection(o.shape()).area > 0.01 for o in rows):
            best = cost, r
    if best:
        best[1].items.append((kind, length))
        return best[1]
    return None


def block(deep: float) -> int:
    """Two-wheelers on both sides of a 2 m way, in a piece of a car row 6 m wide."""
    return 2 * int(deep / BIKE + 1e-6)


def _bikes(found: Found) -> int:
    return sum(r.cars for r in found.bikes) + sum(
        block(r.deep) for r in found.rows for kind, _ in r.items if kind == "bikes")


def share(found: Found, wish: Wish, door: Point) -> dict:
    """Give parts of the rows to disabled people, loading and two-wheelers."""
    door = affinity.rotate(door, -found.turn, origin=(0, 0))

    def near(r):
        return round(r.shape().distance(door), 1)

    short = {"loading": 0, "pairs": 0, "bikes": 0}
    loading = math.ceil(wish.built / 1000) if wish.use == "shops" and \
        wish.level == GROUND else 0
    for n in range(loading):
        if not _spend(found.rows, "loading", LOADING[0], LOADING[1], lambda r: -near(r)):
            short["loading"] = loading - n
            break
    pairs = 0
    while found.rows and pairs < math.ceil((found.cars + 2 * pairs) / 25 - 1e-9):
        if not _spend(found.rows, "pair", PAIR, wish.long, near) and sum(
                bool(_spend(found.rows, "one", ALONE, wish.long, near)) for _ in range(2)) < 2:
            short["pairs"] = 1
            break
        pairs += 1
    found.leftover()
    while (have := _bikes(found)) < wish.bikes:
        if not _spend(found.rows, "bikes", 2 * BIKE_LONG + BIKE_LANE, wish.long,
                      lambda r: -near(r)):
            short["bikes"] = wish.bikes - have
            break
        found.leftover()
    return {"loading": loading - short["loading"], "pairs": pairs, "bikes": have, "short": short}


# --------------------------------------------------------------------------- #
# The spaces on the ground
# --------------------------------------------------------------------------- #


@dataclass
class Space:
    kind: str  # car, wide, bike, loading, way
    shape: Polygon
    turn: float = 0.0  # direction of the lane, seen from the space


_ORDER = ("pair", "one", "bikes", "loading")  # from the start of a row


def spaces(found: Found) -> list[Space]:
    out = []

    def add(kind, row, lo, hi, a, b, out_way=None):
        turn = {"h": 270 if row.up else 90, "v": 180 if row.up else 0}[row.lane.way]
        shape = affinity.rotate(_box(row.lane.way, lo, hi, a, b), found.turn, origin=(0, 0))
        out.append(Space(kind, shape, (out_way if out_way is not None else turn) + found.turn))

    for r in found.rows:
        lo, hi = r.band
        at = r.a
        for kind, length in sorted(r.items, key=lambda i: _ORDER.index(i[0])):
            if kind == "pair":
                add("wide", r, lo, hi, at, at + 3.6)
                add("strip", r, lo, hi, at + 3.6, at + 4.8)
                add("wide", r, lo, hi, at + 4.8, at + PAIR)
            elif kind == "one":
                add("wide", r, lo, hi, at, at + 3.6)
                add("strip", r, lo, hi, at + 3.6, at + ALONE)
            elif kind == "loading":
                front = (lo, lo + LOADING[1]) if r.up else (hi - LOADING[1], hi)
                add("loading", r, *front, at, at + length)
            else:
                add("way", r, lo, hi, at + BIKE_LONG, at + BIKE_LONG + BIKE_LANE)
                for n in range(block(r.deep) // 2):
                    y = lo + n * BIKE if r.up else hi - (n + 1) * BIKE
                    along = 0 if r.lane.way == "h" else 90
                    add("bike", r, y, y + BIKE, at, at + BIKE_LONG, along)
                    add("bike", r, y, y + BIKE, at + BIKE_LONG + BIKE_LANE, at + length,
                        along + 180)
            at += length
        for _ in range(r.cars):
            add("car", r, lo, hi, at, at + r.unit, None if r.unit != LONG else (
                0 if r.lane.way == "h" else 90))
            at += r.unit
    for r in found.bikes:
        for n in range(r.cars):
            add("bike", r, *r.band, r.a + n * BIKE, r.a + (n + 1) * BIKE)
    return out


# --------------------------------------------------------------------------- #
# From a file, and the sheet
# --------------------------------------------------------------------------- #


def typed_columns(outline: Polygon, wish: Wish) -> list[Polygon]:
    """A grid of columns over the outline, from edge to edge."""
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
           for v in (wish.every, wish.column)) or (wish.every and not 0 < wish.column < wish.every):
        raise DrawingError("Give a positive column size and a larger spacing, or zero spacing.")
    if wish.every == 0:
        return []
    x0, y0, x1, y1 = outline.bounds
    half, room = wish.column / 2, outline.buffer(0.01)

    def places(a, b):
        n = max(1, round((b - a - 2 * half) / wish.every))
        return np.linspace(a + half, b - half, n + 1)

    if (x1 - x0) * (y1 - y0) / wish.every / wish.every > 60_000:
        raise DrawingError("The column grid is too large. Check the spacing and drawing units.")
    xs, ys = places(x0, x1), places(y0, y1)
    out = [box(x - half, y - half, x + half, y + half) for x in xs for y in ys]
    return [c for c in out if room.covers(c)]


def _named(layer: str, words: set[str]) -> bool:
    return any(w in layer.lower() for w in words)


def read(content: bytes, name: str, page: int = 1) -> tuple[list[tuple[Polygon, list]], list[str]]:
    """Outlines of a drawing, the likeliest first, each with the columns and cores inside it."""
    try:
        found, whole, notes = land.shapes(content, name, page)
        outlines = land.pick(found, whole)
    except DrawingError as exc:
        level = _walled(content, name, page)
        if level is None:
            raise DrawingError("No parking level was found. Draw its outline as one closed line, "
                               "or type the size.") from exc
        return [level], ["The outline was taken from the outer walls. Compare the size."]
    x, y, *_ = outlines[0].bounds
    here = [(k, affinity.translate(p, -x, -y)) for k, p in found]
    tree = shapely.STRtree([p for _, p in here])
    out = []
    for p in outlines:
        p = affinity.translate(p, -x, -y)
        inside = [here[i] for i in tree.query(p, "contains") if not p.equals(here[i][1])]
        wall = [q for _, q in inside if q.area > 0.75 * p.area]
        if wall:  # the inner line of the outer wall
            p = min(wall, key=lambda q: q.area)
            inside = [(k, q) for k, q in inside if q.area < 0.75 * p.area and p.covers(q)]
        out.append((p, _standing(p, inside)))
    return out, notes


def _walled(content: bytes, name: str, page: int) -> tuple[Polygon, list] | None:
    """A level that is drawn as walls, with gaps for the gate and the doors."""
    try:
        plan = rooms.read(content, name, page if name.lower().endswith(".pdf") else 0)
    except DrawingError:
        return None
    walls = shapely.union_all([plan.filled])
    if walls.is_empty:
        return None
    shut = walls.buffer(3, join_style="mitre").buffer(-3, join_style="mitre")
    outer = max((Polygon(p.exterior) for p in shapely.get_parts(shut)), key=lambda p: p.area)
    thick = 2 * walls.area / max(walls.length, 1e-9)
    level = outer.buffer(-min(thick, 0.5), join_style="mitre").simplify(0.05)
    if level.geom_type != "Polygon" or level.area < 60:
        return None
    # A little of an uneven outer wall may remain at the edge. What stands inside counts.
    stand = [p for p in shapely.get_parts(walls.intersection(level)) if p.area > 0.03]
    stairs = [p for s in plan.stairs for p in shapely.get_parts(s.area)]
    x, y, *_ = level.bounds
    return orient(affinity.translate(level, -x, -y)), [
        affinity.translate(p, -x, -y) for p in [*stand, *stairs] if p.geom_type == "Polygon"]


def _standing(outline: Polygon, inside: list) -> list[Polygon]:
    """Which closed shapes are something that a car cannot drive through."""
    known = any(_named(k, _SOLID) for k, _ in inside)
    out = []
    for k, p in inside:
        frame = np.array(shapely.oriented_envelope(p).exterior.coords) if p.area > 0 else None
        if frame is None or len(frame) < 4:
            continue
        a, b = sorted((np.hypot(*(frame[1] - frame[0])), np.hypot(*(frame[2] - frame[1]))))
        column = 0.15 <= a and b <= 2.5 and p.area >= 0.03
        car = 1.6 <= a <= 3.7 and 3.8 <= b <= 6.5
        if _named(k, _SOLID) or not _named(k, _SKIP) and (
                column or not known and not car and 2 < p.area < 0.35 * outline.area):
            out.append(p)
    return [p for p in shapely.get_parts(shapely.union_all(out)) if p.area > 0] if out else []


def solve(outline: Polygon, solids: list, wish: Wish) -> dict:
    if not isinstance(outline, Polygon) or outline.is_empty or not outline.is_valid:
        raise DrawingError("Give one closed parking level without crossing edges.")
    sizes = (wish.wide, wish.long, wish.lane, wish.rise)
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
           for v in (*sizes, wish.built, wish.plot)) or min(sizes) <= 0 or not isinstance(
            wish.bikes, int) or wish.bikes < 0:
        raise DrawingError("Check the parking sizes, areas and number of two-wheelers.")
    sides = land.sides(outline)
    if not wish.roads or any(not isinstance(i, int) or not 1 <= i <= len(sides)
                             for i in wish.roads) or len(set(wish.roads)) != len(wish.roads):
        raise DrawingError("Choose each entrance side once using its number on this level.")
    if outline.area > 60_000:
        raise DrawingError("This level is larger than 6 hectares. Check the unit of the drawing.")
    if any(not s.is_valid or s.is_empty or s.area <= 0 for s in solids):
        raise DrawingError("Give closed columns and cores of positive area without crossing edges.")
    side = shapely.line_merge(shapely.union_all([LineString(sides[i - 1]) for i in wish.roads]))
    door = max((s for s in solids if not s.buffer(-0.9).is_empty), key=lambda s: s.area,
               default=None)  # stairs and lifts, not a wall
    door = door.centroid if door is not None and door.area > 6 else None
    ramp, moved = None, 0
    if wish.level == INSIDE:
        places = ramps(outline, solids, wish)
        places = [r for r in places if r.first] or places
        tries = [(search(outline, _with(solids, r), side, wish, r.platform, True), r)
                 for r in places[:4]]
        tries = [t for t in tries if t[0]]
        if not tries:
            raise DrawingError(
                f"A straight ramp of {wish.rise * SLOPE + FLAT:.0f} m does not fit in this level "
                "with lanes that reach it. Choose the ramp outside, or a car lift.")
        ramp = max(tries, key=lambda t: _score(t[0]))[1]
        found = search(outline, _with(solids, ramp), side, wish, ramp.platform)
        quick = max(tries, key=lambda t: _score(t[0]))[0]
        found = found if found and _score(found) >= _score(quick) else quick
        moved = len(solids)
        solids = _with(solids, ramp)[:-1]
        moved -= len(solids)
    else:
        found = search(outline, solids, side, wish)
    if not found:
        raise DrawingError("No car space with a lane to the entrance fits here. Pick another "
                           "entrance side, or check the size.")
    gate = affinity.rotate(found.gate, found.turn, origin=(0, 0)) if found.gate else None
    start = gate.interpolate(0.5, normalized=True) if gate is not None else ramp.platform.centroid
    more = share(found, wish, door or start)
    made = spaces(found)
    drive = affinity.rotate(found.drive, found.turn, origin=(0, 0))
    if ramp is not None:
        drive = drive.difference(ramp.platform)
    area = shapely.union_all([drive, *(s.shape for s in made)]).area
    return {"wish": wish, "outline": outline, "solids": solids, "sides": sides, "found": found,
            "gate": gate, "ramp": ramp, "spaces": made, "drive": drive, "area": area,
            "door": door, "moved": moved, **more}


def draw(outline: Polygon, solids: list, wish: Wish, notes: list[str] | None = None) -> Drawing:
    r = solve(outline, solids, wish)
    wish = r["wish"]
    x0, y0, x1, y1 = outline.bounds
    pad = 0.09 * max(x1 - x0, y1 - y0) + 1
    out = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "Parking layout", colors=COLORS)
    out.area(outline, "OUTLINE", "#f7f8fa")
    out.area(r["drive"], "LANE", "#e3e7ec")
    names = {"car": ("CAR SPACES", "#ffffff"), "wide": ("ACCESSIBLE", "#cfe2ff"),
             "strip": ("ACCESSIBLE", "#e6f0ff"), "bike": ("BIKES", "#dff2e1"),
             "way": ("LANE", "#eef1f4"), "loading": ("LOADING", "#fde9c8")}
    number, row, bare = 0, _measured(r["found"]), None
    if row is not None:
        end, mid = _end(row) - row.unit / 2, sum(row.band) / 2
        bare = affinity.rotate(Point(*((end, mid) if row.lane.way == "h" else (mid, end))),
                               r["found"].turn, origin=(0, 0))
    for s in r["spaces"]:
        layer, fill = names[s.kind]
        out.area(s.shape, layer, fill, "#3b5b8c" if s.kind in ("car", "wide") else "#7c8794",
                 0.12 if s.kind == "bike" else 0.25)
        at = np.array(s.shape.centroid.coords[0])
        if s.kind in ("car", "wide"):
            number += 1
            if s.kind == "wide":
                _chair(out, at, s.turn)
            elif not s.shape.contains(bare):
                _car(out, at, s.turn, wish)
            way = math.radians(s.turn)
            spot = at + np.array([math.cos(way), math.sin(way)]) * -0.38 * min(wish.long, 5.5)
            size = min(2.2, 850 / out.scale)
            out.text(spot, str(number), "TEXT", size, s.turn - 90, "#27466f", bold=True)
        elif s.kind == "loading":
            out.label(s.shape, [("LOADING", 2.2, False)], "LOADING", "#8a5a00")
    for p in r["solids"]:
        out.area(p, "COLUMNS", "#59636f" if p.area < COLUMN else "#aab3be", INK, 0.2)
    out.line(outline.exterior.coords[:-1], "OUTLINE", width=0.6, closed=True)
    for p in outline.interiors:
        out.line(p.coords[:-1], "OUTLINE", width=0.4, closed=True)
    _ways(out, r)
    _sizes(out, r)
    for i, s in enumerate(r["sides"]):
        if len(s) == 2:
            out.dim(s[0], s[1], -out.mm(6))
        at = np.array(LineString(s).interpolate(0.5, normalized=True).coords[0])
        if i + 1 not in wish.roads:
            out.text(at + land.facing(s) * out.mm(12), str(i + 1), "TEXT", 2.4, color="#8a94a1")
    out.more["sides"] = [{"n": i + 1, "points": [round(float(v), 3) for v in s.ravel()],
                          "road": i + 1 in wish.roads} for i, s in enumerate(r["sides"])]
    _judge(out, r)
    _tables(out, r)
    out.notes += [*(notes or []), f"Sizes: {rules.GUJARAT}, section 21.2 and table 6.45. The "
                  "authority decides.",
                  "The search tries up to two main wall directions and their perpendiculars. "
                  "Ask a traffic engineer to verify turning space and access.",
                  "Check the clear height of 2.6 m under beams and pipes, and the fire exits."]
    _model(out, r)
    return out


def _car(out: Drawing, at, turn: float, wish: Wish) -> None:
    """A car from above, its nose to the lane."""
    long, wide = min(4.4, wish.long - 0.6), min(1.75, wish.wide - 0.5)
    body = box(-long / 2, -wide / 2, long / 2, wide / 2).buffer(-0.3).buffer(0.3, quad_segs=2)
    glass = box(0.05 * long, -0.4 * wide, 0.2 * long, 0.4 * wide)
    rear = box(-0.38 * long, -0.38 * wide, -0.28 * long, 0.38 * wide)
    for p in (body, glass, rear):
        p = affinity.translate(affinity.rotate(p, turn, origin=(0, 0)), *at)
        out.line(p.exterior.coords[:-1], "CARS", "#a3adb9", 0.1, closed=True)


def _chair(out: Drawing, at, turn: float) -> None:
    """The wheelchair sign, painted to be read from the lane."""
    arc = [(0.05 + 0.5 * math.cos(a), -0.3 + 0.5 * math.sin(a))
           for a in np.radians(np.linspace(110, 335, 14))]
    body = [(-0.02, 0.5), (0.02, -0.05), (0.42, -0.05), (0.62, -0.62), (0.85, -0.56)]
    head = Point(-0.03, 0.78).buffer(0.15, quad_segs=4)

    def put(g):
        g = affinity.scale(g, 1.25, 1.25, origin=(0, 0))
        return affinity.translate(affinity.rotate(g, turn + 90, origin=(0, 0)), *at)

    out.area(put(head), "ACCESSIBLE", "#1259c3")
    for line in (arc, body, [(0.0, 0.25), (0.35, 0.25)]):
        out.line(put(LineString(line)).coords, "ACCESSIBLE", "#1259c3", 0.35)


def _arrow(out: Drawing, a, b, layer: str, color: str, size: float) -> None:
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = (b - a) / max(np.hypot(*(b - a)), 1e-9)
    side = np.array([-d[1], d[0]])
    out.line([a, b], layer, color, 0.35)
    out.area(Polygon([b + d * size, b + side * size * 0.45, b - side * size * 0.45]), layer, color)


def _ways(out: Drawing, r: dict) -> None:
    found, back = r["found"], r["found"].turn
    for k in found.lanes:
        long, mid = k.b - k.a, (k.lo + k.hi) / 2
        wide = k.hi - k.lo
        if long < 8:
            continue
        for n in range(max(1, int(long / 25))):
            at = k.a + long * (n + 0.5) / max(1, int(long / 25))
            for way in (1, -1) if wide > NARROW + 1 else (1,):
                left = way * wide / 4 * (1 if k.way == "h" else -1)  # as India drives
                off = mid + left * (wide > NARROW + 1)
                ends = [(at - way * 1.2, off), (at + way * 1.2, off)]
                ends = [e if k.way == "h" else e[::-1] for e in ends]
                line = affinity.rotate(LineString(ends), back, origin=(0, 0))
                _arrow(out, *line.coords, "LANE", "#8a94a1", 0.7)
    if r["gate"] is not None:
        g = np.array(r["gate"].coords)
        a, b = g[0], g[-1]
        out.line([a, b], "OUTLINE", "#ffffff", 1.2)
        near = min((r["sides"][i - 1] for i in r["wish"].roads),
                   key=lambda s: LineString(s).distance(Point((a + b) / 2)))
        face, mid = land.facing(near), (a + b) / 2
        _arrow(out, mid + face * out.mm(16), mid + face * out.mm(4), "TEXT", "#1259c3", out.mm(3))
        d = b - a
        out.text(mid + face * out.mm(19), f"ENTRY AND EXIT, {np.hypot(*d):.1f} m", "TEXT", 2.4,
                 math.degrees(math.atan2(d[1], d[0])), "#1259c3", bold=True)
    if r["ramp"]:
        p = r["ramp"]
        out.area(p.shape, "RAMP", "#f3e3f5", "#7a3b86", 0.3)
        out.area(p.platform, "RAMP", "#ece7f1", "#7a3b86", 0.15)
        line = np.array(p.line.coords)
        d = line[1] - line[0]
        _arrow(out, line[0] + d * 0.62, line[0] + d * 0.9, "RAMP", "#7a3b86", 1.0)
        out.text(line[0] + d * 0.32, f"RAMP DOWN 1:{SLOPE:g}, {p.wide:g} m WIDE", "RAMP",
                 min(2.4, 1000 * 0.5 * np.hypot(*d) / out.scale / 13),
                 math.degrees(math.atan2(d[1], d[0])), "#7a3b86")


def _measured(found: Found) -> Row | None:
    """The row whose last space carries the sizes."""
    return max((k for k in found.rows if k.cars), key=lambda k: (k.unit != LONG, k.cars),
               default=None)


def _end(row: Row) -> float:
    return row.a + sum(w for _, w in row.items) + row.cars * row.unit


def _sizes(out: Drawing, r: dict) -> None:
    """One space and one lane are measured."""
    found = r["found"]
    row = _measured(found)
    if row is None:
        return
    lo, hi = row.band
    end = _end(row)

    def show(a, b):
        if row.lane.way == "v":
            a, b = a[::-1], b[::-1]
        a, b = np.array(affinity.rotate(LineString([a, b]), found.turn, origin=(0, 0)).coords)
        out.dim(a, b, 0.0)

    front = lo + 0.12 * (hi - lo) if row.up else hi - 0.25 * (hi - lo)
    show((end - row.unit, front), (end, front))
    show((end - row.unit / 5, lo), (end - row.unit / 5, hi))
    show((end - row.unit / 2, row.lane.lo), (end - row.unit / 2, row.lane.hi))


def _count(made: list[Space], *kinds) -> int:
    return sum(s.kind in kinds for s in made)


def _judge(out: Drawing, r: dict) -> None:
    wish, made, found = r["wish"], r["spaces"], r["found"]
    cars, wide = _count(made, "car", "wide"), _count(made, "wide")
    out.check(True, f"{cars} car space{'' if cars == 1 else 's'} and {_count(made, 'bike')} "
              "two-wheelers fit. Every one has a lane to the "
              f"{'gate' if r['ramp'] is None else 'ramp'}", "section 21.2")
    need = rules.parking(rules.PLACES["auda"], wish.use, wish.plot or round(r["outline"].area, 7),
                         wish.built, 0) if wish.built and wish.use in (
        rules.FLATS, rules.SHOPS) else None
    if need:
        levels = max(1, math.ceil((need["area"] - 1e-8) / r["area"]))
        out.check(levels <= 1 or None, f"The rules ask for {need['area']:.0f} sq m of parking, "
                  f"{100 * need['visitors']:.0f}% for visitors included. This level gives "
                  f"{r['area']:.0f} sq m" + ("" if levels <= 1 else
                                             f", so {levels} levels like it are needed"),
                  "table 6.45")
        bikes = sum(s.shape.area for s in made if s.kind in ("bike", "way"))
        half = (r["area"] - bikes) * max(levels, 1)
        out.check(half >= need["area"] / 2, "At least half of the asked parking is for cars"
                  if half >= need["area"] / 2 else "Half of the asked parking must be for cars. "
                  "Ask for fewer two-wheelers", "general requirements, no. 4")
    small = wish.wide < 2.5 or wish.long < 5.5
    if small:
        out.check(False, f"A car space must be 2.5 x 5.5 m. You chose {wish.wide:g} x "
                  f"{wish.long:g} m", "section 21.2")
    if wish.lane < 5.5:
        out.check(False, f"A lane between two rows must be 5.5 m wide. You chose {wish.lane:g} m",
                  "section 21.2")
    if wide:
        out.check(not r["short"]["pairs"] or None, f"{wide} wide spaces for disabled people"
                  + (", one pair is missing" if r["short"]["pairs"] else ""),
                  "section 21.2: two for every 25 cars")
        if r["door"] is not None:
            far = max(s.shape.distance(r["door"]) for s in made if s.kind == "wide")
            out.check(far <= 30, f"The farthest wide space is {far:.0f} m from the core. 30 m is "
                      "the most to the entrance", "section 21.2")
    elif cars:
        out.check(None, "No pair of wide spaces for disabled people fits", "section 21.2")
    if wish.use == "shops" and wish.built and wish.level != GROUND:
        out.check(None, f"Loading spaces of 5 x 10 m are needed at the ground: "
                  f"{math.ceil(wish.built / 1000)}", "one for every 1,000 sq m of floor")
    elif wish.use == "shops" and wish.built:
        want = r["loading"] + r["short"]["loading"]
        out.check(not r["short"]["loading"], f"{r['loading']} of {want} loading spaces of 5 x 10 "
                  "m fit", "one for every 1,000 sq m of floor")
    if r["short"]["bikes"]:
        out.check(False, f"{r['short']['bikes']} two-wheelers of the {wish.bikes} do not fit")
    if wish.level != GROUND:
        size = round(r["outline"].area, 7)
        broad = "3 m" if size <= 750 else "6 m, or two of 3.25 m"
        out.check(True if r["ramp"] else None, f"Ramp: {broad} wide, "
                  f"{wish.rise * SLOPE:.1f} m long for {wish.rise:g} m, with {FLAT} m level at "
                  "both ends" + ("" if r["ramp"] else ". Keep this free outside"),
                  "section 21.1, 1:7 at most")
        if r["moved"]:
            out.check(None, f"{r['moved']} column{'' if r['moved'] == 1 else 's'} stood in the "
                      "ramp and must move. Ask the structural engineer")
        if r["ramp"] and not r["ramp"].first:
            out.check(None, f"The ramp starts at side {r['ramp'].side}. Keep a way to it from the "
                      "road")
        out.check(None, "Basement: 3 m from the plot line at the back and sides, none in the road "
                  "margin, 2.8 to 4.5 m high", "clause 8.13")
    short = [r.unit - (r.b - _end(r)) for r in found.rows if r.unit == wish.wide]
    short = [s for s in short if 0.001 < s <= 0.3]
    if len(short) > 2:
        out.check(None, f"With up to {math.ceil(100 * max(short))} cm more between the columns, "
                  f"{len(short)} more cars fit", "slimmer columns, or a little farther apart")
    far = _dead_end(found)
    if far > DEAD:
        out.check(None, f"A lane ends at a wall after {far:.0f} m. Drivers must turn in a free "
                  "space there", "good practice, no rule")


def _dead_end(found: Found) -> float:
    across = {w: [k for k in found.lanes if k.way != w] for w in "hv"}
    worst = 0.0
    for k in found.lanes:
        at = [(o.lo + o.hi) / 2 for o in across[k.way]
              if o.a <= k.hi and o.b >= k.lo and k.a <= (o.lo + o.hi) / 2 <= k.b]
        if at:
            worst = max(worst, min(at) - k.a, k.b - max(at))
        else:
            worst = max(worst, k.b - k.a)
    return worst


def _tables(out: Drawing, r: dict) -> None:
    made, wish = r["spaces"], r["wish"]
    cars = _count(made, "car", "wide")
    rows = [["Car spaces", _count(made, "car")],
            ["Wide spaces, 3.6 m", _count(made, "wide")], ["All cars", cars],
            ["Two-wheelers, 0.9 x 2.0 m", _count(made, "bike")]]
    if r["loading"]:
        rows.append(["Loading, 5 x 10 m", r["loading"]])
    out.table("What fits", None, rows)
    outline = r["outline"].area
    taken = shapely.union_all(r["solids"]).intersection(r["outline"]).area
    rows = [["Level", round(outline, 2)], ["Columns and cores", round(taken, 2)],
            ["Lanes", round(r["drive"].area, 2)],
            ["Parking area", round(r["area"], 2)],
            ["For each car", round((r["area"] - sum(
                s.shape.area for s in made if s.kind in ("bike", "way", "loading")))
                / max(cars, 1), 2)]]
    if r["ramp"]:
        rows.insert(3, ["Ramp", round(r["ramp"].shape.area + r["ramp"].platform.area, 2)])
    out.table("Areas, sq m", None, rows)
    out.table("Sizes, m", None, [["Car space", f"{wish.wide:g} x {wish.long:g}"],
                                 ["Lane between rows", f"{wish.lane:g}"],
                                 ["Lane with one row along it", f"{NARROW:g}"]])


def _model(out: Drawing, r: dict) -> None:
    out.materials = {"floor": (0.80, 0.81, 0.82, 1.0), "lane": (0.45, 0.47, 0.50, 1.0),
                     "column": (0.72, 0.73, 0.74, 1.0), "space": (0.93, 0.94, 0.95, 1.0),
                     "wide": (0.45, 0.63, 0.92, 1.0), "bikes": (0.55, 0.76, 0.58, 1.0),
                     "car": (0.86, 0.87, 0.89, 1.0), "glass": (0.22, 0.27, 0.33, 1.0),
                     "red": (0.72, 0.20, 0.18, 1.0), "blue": (0.16, 0.33, 0.58, 1.0),
                     "ramp": (0.62, 0.50, 0.66, 1.0)}

    def add(name, material, shape, low, high):
        for p in shapely.get_parts(shape):
            if p.geom_type == "Polygon" and p.area > 0.01:
                out.solids.append(_Solid(name, material, shapely.geometry.polygon.orient(p), low,
                                         high, "Model"))

    add("Floor", "floor", r["outline"], -0.2, 0.0)
    add("Lane", "lane", r["drive"], 0.0, 0.02)
    fill = {"car": "space", "wide": "wide", "strip": "wide", "bike": "bikes", "loading": "floor"}
    n = 0
    for s in r["spaces"]:
        if s.kind in fill:
            add("Space", fill[s.kind], s.shape.buffer(-0.05, join_style="mitre"), 0.0, 0.03)
        if s.kind != "car":
            continue
        n += 1
        if n % 7 in (3, 5):  # some stay empty, as in life
            continue
        at = s.shape.centroid.coords[0]
        for low, high, a, b, half, material in (
                (0.25, 0.85, -2.1, 2.1, 0.85, ("car", "blue", "car", "red")[n % 4]),
                (0.85, 1.4, -1.5, 0.8, 0.75, "glass")):
            p = affinity.rotate(box(a, -half, b, half), s.turn, origin=(0, 0))
            add("Car", material, affinity.translate(p, *at), low, high)
    high = 2.8
    for p in r["solids"]:
        add("Column", "column", p, 0.0, high)
    if r["ramp"]:
        p, steps = r["ramp"], 24
        line = np.array(p.line.coords)
        d = (line[1] - line[0]) / steps
        side = np.array([-d[1], d[0]]) / np.hypot(*d) * p.wide / 2
        for i in range(steps):
            a, b = line[0] + d * i, line[0] + d * (i + 1)
            top = r["wish"].rise * (1 - (i + 0.5) / steps)
            add("Ramp", "ramp", Polygon([a + side, a - side, b - side, b + side]),
                max(0, top - 0.25), top)
