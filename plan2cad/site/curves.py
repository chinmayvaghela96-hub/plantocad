"""The line of a road in plan and in height, by IRC 73 (2023), IRC 86 (2018) and IRC SP 23."""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np
import shapely
from shapely.geometry import LineString

from ..model import DrawingError

LAND = ("plain", "rolling", "hilly", "steep")
FRICTION = 0.15  # sideways, both codes
_X, _W = np.polynomial.legendre.leggauss(12)


@dataclass(frozen=True)
class Kind:
    """A class of road. Pairs are what the code wants and what it allows if it must."""

    name: str
    town: bool
    speed: dict[str, tuple[int, int]]
    grade: dict[str, tuple[float, float]]  # percent
    radius: dict[str, tuple[int, int]] = field(default_factory=dict)
    most: tuple[float, float] = (0.04, 0.04)  # superelevation in flat and in hilly land
    lanes: int = 2


def _by_land(*pairs) -> dict:
    return dict(zip(LAND, pairs))


# IRC 86 clause 9.2 has one limit of 4 percent. In hills the limits of IRC 73 table 7.2 are allowed.
_TOWN = _by_land((4, 4), (4, 4), (5, 7), (6, 8))
_OTHER = _by_land((3.3, 5), (3.3, 5), (5, 7), (6, 8))
KINDS = {
    "main": Kind("Main town road (arterial)", True,
                 _by_land((60, 40), (50, 40), (40, 30), (40, 30)),
                 _TOWN, lanes=4),
    "collector": Kind("Collector street", True, _by_land((40, 30), (40, 30), (30, 20), (30, 20)),
                      _TOWN),
    "local": Kind("Local street", True, _by_land((30, 20), (30, 20), (20, 20), (20, 20)), _TOWN),
    "highway": Kind("Highway (national or state)", False,
                    _by_land((100, 80), (100, 80), (50, 40), (40, 30)),
                    _by_land((2.5, 3.3), (2.5, 3.3), (5, 6), (6, 7)),
                    _by_land((400, 250), (400, 250), (150, 75), (150, 75)), (0.07, 0.07)),
    "district": Kind("District road", False, _by_land((80, 65), (65, 50), (40, 30), (30, 20)),
                     _OTHER, _by_land((230, 155), (155, 90), (50, 30), (30, 14)), (0.07, 0.10)),
    "village": Kind("Village road", False, _by_land((50, 40), (50, 40), (30, 20), (30, 20)),
                    _OTHER, _by_land((90, 60), (90, 60), (30, 13), (30, 13)), (0.07, 0.10), 1),
}

# Speed: distance to stop. IRC 86 table 7.1 and IRC 73 table 5.2.
STOP_TOWN = {20: 20, 30: 30, 40: 45, 50: 60, 60: 80, 70: 105, 80: 120}
STOP = {20: 20, 25: 25, 30: 30, 40: 45, 50: 60, 60: 80, 65: 90, 80: 130, 100: 180, 120: 250}
# Up to this speed: change of gradient that needs no curve, shortest curve. Tables 9.2 and 7.5.
LEAST = ((35, 1.5, 15), (40, 1.2, 20), (50, 1.0, 30), (60, 0.8, 40), (80, 0.6, 50), (100, 0.5, 60))
# IRC 86 table 8.2, for 4 percent.
TIGHT_TOWN = {20: 20, 30: 40, 40: 70, 50: 105, 60: 150, 70: 200, 80: 265}


@dataclass(frozen=True)
class Rules:
    """What one road has to keep, at its design speed."""

    kind: Kind
    land: str
    speed: int
    camber: float = 0.025
    wide: float = 7.0  # one carriageway
    apart: bool = False  # two carriageways, each turned about its inner edge

    @property
    def steep(self) -> bool:
        return self.land in ("hilly", "steep")

    @property
    def stops(self) -> dict[int, int]:
        return STOP_TOWN if self.kind.town else STOP

    def stop(self, speed: int) -> int:
        if not isinstance(speed, (int, float, np.number)) or not 0 < speed <= max(self.stops):
            raise DrawingError("Choose a speed within the stopping distance table for this road.")
        return next(d for v, d in self.stops.items() if v >= speed)

    def tight(self, speed: int) -> float:
        """The smallest radius for a speed."""
        k = self.kind
        if k.town and not self.steep:
            self.stop(speed)
            return TIGHT_TOWN[min(v for v in TIGHT_TOWN if v >= speed)]
        for v, r in zip(k.speed[self.land], k.radius.get(self.land, ())):
            if v == speed:
                return r
        return math.ceil(speed ** 2 / (127 * (self.lift_most(0) + FRICTION)))

    def lift_most(self, radius: float) -> float:
        k = self.kind
        if k.name.startswith("Highway") and radius >= k.radius[self.land][0]:
            return 0.05
        return k.most[self.steep]

    def speed_for(self, radius: float) -> int:
        """The design speed, or the highest lower one that this radius allows."""
        for v in sorted({self.speed, *self.stops}, reverse=True):
            if v <= self.speed and radius >= self.tight(v) - 1e-6:
                return v
        return min(self.stops)

    def lift(self, radius: float, speed: int) -> float:
        """Superelevation: three quarters of the speed held by the slope. 0: the camber stays."""
        e = speed ** 2 / (225 * radius)
        return 0.0 if e < self.camber - 1e-9 else min(e, self.lift_most(radius))

    def wider(self, radius: float) -> float:
        """Extra width of one carriageway. IRC 73 table 6.7 and IRC 86 table 8.4."""
        two = next((w for r, w in ((40, 1.5), (60, 1.2), (100, 0.9), (300, 0.6))
                    if radius <= r), 0.0)
        one = next((w for r, w in ((20, 0.9), (60, 0.6)) if radius <= r), 0.0)
        lanes = max(1, round(self.wide / 3.5))
        return one if lanes == 1 else two * lanes / 2

    def ease(self, radius: float, speed: int) -> float:
        """Length of the transition: by comfort and by how fast the edge may rise."""
        e = self.lift(radius, speed)
        if not e:
            return 0.0
        comfort = min(0.8, max(0.5, 80 / (75 + speed)))
        run = 60 if self.steep else 150
        half = self.wide + self.wider(radius)
        need = [0.0215 * speed ** 3 / (comfort * radius), e * run * half / (1 if self.apart else 2)]
        if self.kind.town:
            need.append((1.0 if self.steep else 2.7) * speed ** 2 / radius)
        return max(15.0, 5 * math.ceil(max(need) / 5 - 1e-6))


# --------------------------------------------------------------------------- #
# In plan
# --------------------------------------------------------------------------- #


@dataclass
class Curve:
    """One bend with a transition before and after it."""

    at: np.ndarray  # where the straights meet
    angle: float  # turned by, radians, left is positive
    radius: float = 0.0
    speed: int = 0
    lift: float = 0.0
    ease: float = 0.0
    wider: float = 0.0
    start: float = 0.0  # chainage where the first transition begins
    given: bool = False

    @property
    def round(self) -> float:
        """Length of the circular part."""
        return self.radius * abs(self.angle) - self.ease

    @property
    def points(self) -> tuple[float, float, float, float]:
        a = self.start
        return a, a + self.ease, a + self.ease + self.round, a + 2 * self.ease + self.round

    @property
    def tangent(self) -> float:
        return tangent(self.radius, self.ease, abs(self.angle)) if self.radius else 0.0


def _spiral(ease: float, radius: float) -> tuple[float, float]:
    """End of a clothoid that starts at 0 along x."""
    if not ease:
        return 0.0, 0.0
    u = ease * (_X + 1) / 2
    turn = u * u / (2 * radius * ease)
    return (float(ease / 2 * (_W * np.cos(turn)).sum()),
            float(ease / 2 * (_W * np.sin(turn)).sum()))


def tangent(radius: float, ease: float, angle: float) -> float:
    """From the meeting point of the straights to where the curve starts."""
    half = ease / (2 * radius)
    x, y = _spiral(ease, radius)
    shift = y - radius * (1 - math.cos(half))
    return (radius + shift) * math.tan(angle / 2) + x - radius * math.sin(half)


@dataclass
class Line:
    """Straights, transitions and arcs, one after the other."""

    curves: list[Curve]
    parts: list[tuple[float, float, float, float, float, float, float]]
    # each: chainage, length, curvature at both ends, x, y, direction
    length: float

    def at(self, s) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Place, direction and curvature at chainages. Exact to well below a millimetre."""
        s = np.atleast_1d(np.asarray(s, float))
        begin = np.array([p[0] for p in self.parts])
        row = np.array(self.parts)[np.clip(np.searchsorted(begin, s, "right") - 1, 0, None)]
        u = s - row[:, 0]
        k0 = row[:, 2]
        grow = (row[:, 3] - k0) / np.maximum(row[:, 1], 1e-12)
        t = u[:, None] * (_X + 1) / 2
        way = row[:, 6, None] + k0[:, None] * t + grow[:, None] * t * t / 2
        x = row[:, 4] + u / 2 * (np.cos(way) @ _W)
        y = row[:, 5] + u / 2 * (np.sin(way) @ _W)
        return np.c_[x, y], row[:, 6] + k0 * u + grow * u * u / 2, k0 + grow * u

    def beside(self, s, off) -> np.ndarray:
        """Places at an offset, left is positive."""
        p, way, _ = self.at(s)
        return p + np.c_[-np.sin(way), np.cos(way)] * np.broadcast_to(off, len(p))[:, None]

    def drawn(self, step=1.0) -> LineString:
        n = max(2, math.ceil(self.length / step) + 1)
        return LineString(self.at(np.linspace(0, self.length, n))[0])


def join(ends: np.ndarray, curves: list[Curve]) -> Line:
    """The whole line from the two ends and the bends between them."""
    way = np.array([ends[0], *(c.at for c in curves), ends[1]])
    legs = np.diff(way, axis=0)
    turn = np.arctan2(legs[:, 1], legs[:, 0])
    parts, s, before = [], 0.0, 0.0

    def add(length, k0, k1):
        nonlocal s, here
        if length > 1e-9:
            parts.append((s, length, k0, k1, *here))
            spot, away, _ = Line([], [(0.0, length, k0, k1, *here)], length).at(length)
            here = (*map(float, spot[0]), float(away[0]))
            s += length

    here = (float(ends[0][0]), float(ends[0][1]), float(turn[0]))
    for i, leg in enumerate(legs):
        after = curves[i].tangent if i < len(curves) else 0.0
        long = float(np.hypot(*leg))
        # Each straight starts from its own corner again, so no error grows along the road.
        d = leg / long
        here = (*map(float, way[i] + d * before), float(turn[i]))
        add(long - before - after, 0.0, 0.0)
        if i < len(curves):
            c = curves[i]
            c.start = s
            if c.radius:
                k = math.copysign(1 / c.radius, c.angle)
                add(c.ease, 0.0, k)
                add(c.round, k, k)
                add(c.ease, k, 0.0)
        before = after
    return Line(curves, parts, s)


def _angles(way: np.ndarray) -> np.ndarray:
    d = np.diff(way, axis=0)
    a = np.arctan2(d[:, 1], d[:, 0])
    return (np.diff(a) + math.pi) % (2 * math.pi) - math.pi


def _size(c: Curve, radius: float, rules: Rules) -> None:
    c.radius = float(radius)
    c.speed = rules.speed_for(radius)
    c.lift = rules.lift(radius, c.speed)
    c.ease = rules.ease(radius, c.speed)
    c.wider = rules.wider(radius)


def _least(angle: float, rules: Rules, want: float) -> float:
    """The smallest radius from ``want`` on whose transitions fit into the turn."""
    r = want
    while r < 1e5:
        v = rules.speed_for(r)
        if rules.ease(r, v) <= r * abs(angle) * 0.9:
            return r
        r = max(_step(r * 1.02 + 1), r + _by(r))
    return r


def _by(r: float) -> int:
    return 1 if r < 60 else 5 if r < 300 else 10 if r < 1000 else 50


def _step(r: float) -> float:
    """Radii that people set out: 45, 230, 1250."""
    return _by(r) * math.floor(r / _by(r) + 1e-6)


def _alignment(way) -> np.ndarray:
    message = "Give at least two distinct road points with finite eastings and northings."
    try:
        way = np.asarray(way, float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise DrawingError(message) from exc
    if way.ndim != 2 or way.shape[1] != 2 or len(way) < 2 or not np.isfinite(way).all():
        raise DrawingError(message)
    with np.errstate(over="ignore"):
        legs = np.hypot(*np.diff(way, axis=0).T)
    if not np.isfinite(legs).all() or (legs <= 1e-9).any():
        raise DrawingError(message)
    return way


def plan(way: np.ndarray, rules: Rules, radii: dict[int, float] | None = None,
         near: float = 5.0) -> tuple[Line, list[str]]:
    """Curves at the corners of a line: as wide as the straights and the place allow."""
    radii, notes = radii or {}, []
    way = _alignment(way)
    if any(not isinstance(r, (float, int, np.number)) or not math.isfinite(r) or r < 0
           for r in radii.values()):
        raise DrawingError("Give each radius in metres, or use zero for an automatic radius.")
    angle, legs = _angles(way), np.hypot(*np.diff(way, axis=0).T)
    curves = [Curve(way[i + 1], float(a), given=bool(radii.get(i))) for i, a in enumerate(angle)]
    bends = [i for i, a in enumerate(angle) if abs(a) > math.radians(1) or radii.get(i)]
    if any(abs(angle[i]) < 1e-12 for i in bends):
        raise DrawingError("Remove the bend radius at a point on a straight.")
    if any(abs(angle[i]) > math.radians(165) for i in bends):
        raise DrawingError("The line of the road turns back on itself. Check the order of its "
                           "points.")
    for i in bends:
        if radii.get(i):
            _size(curves[i], radii[i], rules)
            continue
        half = math.tan(abs(angle[i]) / 2)
        want = rules.tight(rules.speed)
        # A flat bend stays near the drawn corner, so the road keeps to its land.
        wide = near / (1 / math.cos(angle[i] / 2) - 1)
        _size(curves[i], _least(
            angle[i], rules, max(want, _step(min(wide, 20 * want, 0.45 * min(
                legs[i], legs[i + 1]) / half)))), rules)

    def room(i):
        """What is left of the straights beside bend i."""
        got = []
        for leg, other in ((i, i - 1), (i + 1, i + 1)):
            used = curves[other].tangent if 0 <= other < len(curves) and curves[other].radius else 0
            got.append(legs[leg] - used - curves[i].tangent)
        return min(got)

    for _ in range(4000):
        bad = [i for i in bends if room(i) < -1e-6 and not curves[i].given]
        bad = [i for i in bad if curves[i].radius > 14]
        if not bad:
            break
        i = max(bad, key=lambda i: curves[i].tangent)
        smaller = _step(curves[i].radius * 0.97 - 0.5)
        _size(curves[i], max(smaller, 13), rules)
        if curves[i].round < 0:  # the turn is too small for a transition at this speed
            _size(curves[i], _least(angle[i], rules, curves[i].radius), rules)
            curves[i].given = True
    if any(room(i) < -1e-6 for i in bends):
        raise DrawingError("Two bends are too close together for any curve between them. Give "
                           "fewer corner points, or a smaller radius.")
    for c in curves:
        if c.radius and c.radius < rules.tight(c.speed) - 1e-6:
            raise DrawingError("Increase the bend radius to meet the lowest design speed.")
        if c.round < -1e-9:
            raise DrawingError("Increase the radius so both transitions fit within the turn.")
        c.given = False
    return join(way[[0, -1]], curves), notes


def _table(rules: Rules) -> np.ndarray:
    """Radii to try, each with its transition."""
    r = np.geomspace(12, 6000, 160)
    return np.c_[r, [rules.ease(v, rules.speed_for(v)) for v in r]]


def _arc_fit(a, b, corner, points, table) -> tuple[float, float, float]:
    """The bend between two straights nearest to the points: radius, tangent, largest gap."""
    u, v = a - corner, b - corner
    la, lb = np.hypot(*u), np.hypot(*v)
    u, v = u / la, v / lb
    half = math.acos(np.clip(u @ v, -1, 1)) / 2  # between the straights
    if half > math.radians(89.5):
        d = np.abs((points - corner) @ [-u[1], u[0]])
        return 0.0, 0.0, float(d.max(initial=0))
    r, ease = table.T
    shift = ease ** 2 / (24 * r)
    tangent = (r + shift) / math.tan(half) + ease / 2
    good = (tangent <= min(la, lb) + 1) & (ease <= r * (math.pi - 2 * half))
    if not good.any():
        return 0.0, 0.0, math.inf
    r, ease, shift, tangent = (x[good][:, None] for x in (r, ease, shift, tangent))
    middle = (u + v) / np.hypot(*(u + v))
    p = points - corner
    first = p @ u > p @ v
    along = np.where(first, p @ u, p @ v)
    side = np.where(first, np.sign(middle @ [-u[1], u[0]]) * (p @ [-u[1], u[0]]),
                    np.sign(middle @ [-v[1], v[0]]) * (p @ [-v[1], v[0]]))
    into = tangent - along[None]  # past the start of the transition
    way = (r + shift) / math.sin(half)
    arc = np.abs(np.hypot(p[None, :, 0] - way * middle[0], p[None, :, 1] - way * middle[1]) - r)
    spiral = np.abs(side[None] - np.clip(into, 0, None) ** 3 / (6 * r * np.maximum(ease, 1e-6)))
    gap = np.where(into < ease, spiral, arc).max(1, initial=0)
    n = int(np.argmin(gap))
    return float(r[n, 0]), float(tangent[n, 0]), float(gap[n])


def _dots(line: np.ndarray) -> np.ndarray:
    """The measured points, and more only on pieces far longer than the rest: those are straight."""
    long = np.hypot(*np.diff(line, axis=0).T)
    most = 4 * float(np.median(long))
    out = [line[:1]]
    for a, b, d in zip(line, line[1:], long):
        n = min(math.ceil(d / most), 200) if d > most else 1
        out.append(a + (b - a) * np.linspace(0, 1, n + 1)[1:, None])
    return np.concatenate(out)


def corners(line: np.ndarray, rules: Rules, table: np.ndarray, close=0.3) -> np.ndarray:
    """The straights of a measured line: the corner points where they would meet.

    Every way to call some pieces straight and the rest bends is weighed, few bends against a
    small gap to the measured points.
    """
    path = LineString(line)
    dots = _dots(line)
    where = shapely.line_locate_point(path, shapely.points(dots))
    order = np.argsort(where)
    dots, where = dots[order], where[order]
    way = shapely.get_coordinates(path.simplify(close / 2))
    at = shapely.line_locate_point(path, shapely.points(way))
    legs = []
    for (a, b), (p, q) in zip(pairwise(at), pairwise(way)):
        some = dots[(where >= a) & (where <= b)]
        if len(some) > 5 and 0 < len(legs) < len(way) - 2:  # through all its points
            middle = some.mean(0)
            d = np.linalg.svd(some - middle, full_matrices=False)[2][0]
            p, q = middle + d * ((p - middle) @ d), middle + d * ((q - middle) @ d)
        legs.append((p, q, a, b))
    count = len(legs)

    def meet(m, n):
        (p, q, *_), (r, s, *_) = legs[m], legs[n]
        d, e = q - p, s - r
        cross = d[0] * e[1] - d[1] * e[0]
        if abs(cross) < 1e-3 * np.hypot(*d) * np.hypot(*e):
            return (q + r) / 2
        return p + d * (((r - p)[0] * e[1] - (r - p)[1] * e[0]) / cross)

    def judge(m, n):
        """One bend in place of everything between two straights: cost, and what is left of both."""
        (p, q, a, b), (r, s, c, e) = legs[m], legs[n]
        d, f = q - p, s - r
        turn = math.acos(np.clip(d @ f / (np.hypot(*d) * np.hypot(*f)), -1, 1))
        if turn > math.radians(165):
            return math.inf, None, None
        corner = meet(m, n)
        if (corner - p) @ d <= 0 or (s - corner) @ f <= 0:
            return math.inf, None, None
        some = dots[(where >= (a if m == 0 else (a + b) / 2))
                    & (where <= (e if n == count - 1 else (c + e) / 2))]
        size, tangent, gap = _arc_fit(p, s, corner, some, table)
        # A bend too tight for the speed is taken only where the road really has one.
        return (1 + (gap / close) ** 2 + (3 if 0 < size < tight else 0),
                corner - tangent * d / np.hypot(*d), corner + tangent * f / np.hypot(*f))

    tight = rules.tight(rules.speed)
    cost, back = np.full(count, np.inf), np.zeros(count, int)
    cost[0] = 0
    ends = [legs[0][0]] * count  # where the bend before each straight ends
    for n in range(1, count):
        for m in range(max(0, n - 40), n):
            value, start, end = judge(m, n)
            if value < math.inf and (start - ends[m]) @ (legs[m][1] - legs[m][0]) < -1:
                value = math.inf  # it would begin before the last one is over
            value = cost[m] + min(value, 1e4 * (n - m))
            if value < cost[n]:
                cost[n], back[n], ends[n] = value, m, legs[n][0] if end is None else end
    keep, n = [count - 1], count - 1
    while n:
        n = int(back[n])
        keep.append(n)
    keep.reverse()
    return np.array([line[0], *(meet(m, n) for m, n in pairwise(keep)), line[-1]])


def follow(line: np.ndarray, rules: Rules) -> tuple[Line, float]:
    """The proper road nearest to a measured line, and the largest distance between them."""
    line, table = _alignment(line), _table(rules)
    if not LineString(line).is_simple or np.array_equal(line[0], line[-1]):
        raise DrawingError("Split a crossing or closed alignment into open road sections.")
    return _nearest(line, corners(line, rules, table), rules, table)


def _nearest(line, way, rules: Rules, table) -> tuple[Line, float]:
    path = LineString(line)
    points = _dots(line)
    dots = shapely.points(points)

    def gaps(road: Line) -> np.ndarray:
        s = shapely.line_locate_point(road.drawn(2.0), dots)
        p, turn, _ = road.at(np.minimum(s, road.length))
        return ((points - p) * np.c_[-np.sin(turn), np.cos(turn)]).sum(1)

    legs = np.hypot(*np.diff(way, axis=0).T)
    radii = {}
    where = shapely.line_locate_point(path, shapely.points(way))
    along = shapely.line_locate_point(path, dots)
    for i in range(len(way) - 2):
        some = points[(along >= (where[i] + where[i + 1]) / 2)
                      & (along <= (where[i + 1] + where[i + 2]) / 2)]
        radii[i] = _arc_fit(way[i], way[i + 2], way[i + 1], some, table)[0]

    def build(way, radii):
        angle = _angles(way)
        given = {i: max(_step(max(r, 13)), 13) for i, r in radii.items()
                 if r and abs(angle[i]) > math.radians(1)}
        given = {i: _least(angle[i], rules, r) for i, r in given.items()}
        for _ in range(60):
            try:
                return plan(way, rules, given)[0]
            except DrawingError:
                given = {i: max(13, _step(0.93 * r)) for i, r in given.items()}
        raise DrawingError("No smooth road fits along this line. Check the order of its points.")

    try:
        best = build(way, radii)
    except DrawingError:
        if len(way) < 4:
            raise
        weak = int(np.abs(_angles(way)).argmin()) + 1  # one bend less may leave room
        return _nearest(line, np.delete(way, weak, 0), rules, table)
    worst = float(np.abs(gaps(best)).max())
    if len(way) == 2 or len(way) > 42 or legs.min() < 1:
        return best, worst
    # Move the corners and radii so that the squares of the gaps become least.
    x = np.concatenate([way[1:-1].ravel(), np.log([c.radius or 1e4 for c in best.curves])])
    n = len(way) - 2

    def road(x):
        w = np.vstack([way[:1], x[:2 * n].reshape(-1, 2), way[-1:]])
        return build(w, {i: math.exp(v) for i, v in enumerate(x[2 * n:])})

    here = gaps(best)
    score = float((here ** 2).sum())
    size = np.r_[np.full(2 * n, 0.5), np.full(n, 0.08)]
    damp = 1e-3
    for _ in range(8):
        slopes = []
        for j in range(len(x)):
            y = x.copy()
            y[j] += size[j]
            try:
                slopes.append((gaps(road(y)) - here) / size[j])
            except DrawingError:
                slopes.append(np.zeros(len(here)))
        j = np.array(slopes).T
        square = j.T @ j
        for _ in range(5):
            move = np.linalg.solve(square + damp * np.diag(np.diag(square) + 1e-6), -j.T @ here)
            y = x + np.clip(move, -20 * size, 20 * size)
            try:
                got = road(y)
                new = gaps(got)
            except DrawingError:
                new = np.full(len(here), 1e3)
            if (new ** 2).sum() < score:
                break
            damp *= 8
        else:
            break
        gain = score - float((new ** 2).sum())
        x, here, best, score, damp = y, new, got, score - gain, damp / 5
        if gain < 1e-3 * score + 1e-6:
            break
    return best, float(np.abs(here).max())


def falls(road: Line, s: np.ndarray, camber: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Slope of the left and the right half away from the middle, and the share of the bend."""
    left, right = np.zeros(len(s)), np.zeros(len(s))
    inner_left, inner_right = np.zeros(len(s)), np.zeros(len(s))
    wider = np.zeros(len(s))
    for c in road.curves:
        if not c.radius:
            continue
        a, b, d, e = c.points
        if c.ease:
            share = np.minimum((s - a) / c.ease, (e - s) / c.ease)
        else:
            share = np.where((s >= a) & (s <= e), 1.0, -1e9)
        full = np.clip(share, 0, 1)
        wider = np.maximum(wider, c.wider * full)
        if not c.lift:
            continue
        # First the outer half loses its camber on the straight, then both halves turn as one.
        out = np.clip(c.lift * np.minimum(share, 1) + camber, 0, None)
        inn = -np.clip(c.lift * full - camber, 0, None)
        if c.angle > 0:
            inner_left, right = np.minimum(inner_left, inn), np.maximum(right, out)
        else:
            left, inner_right = np.maximum(left, out), np.minimum(inner_right, inn)
    # Overlapping runouts remove the adverse camber only once.
    return left + inner_left - camber, right + inner_right - camber, wider


def setback(radius: float, length: float, stop: float, lane: float) -> float:
    """Free width inside a bend, from the middle of the road. IRC 73 equations 6.7 and 6.8."""
    if not all(isinstance(x, (float, int, np.number)) and math.isfinite(x)
               for x in (radius, length, stop, lane)) or not (
            0 <= lane < radius and length >= 0 and stop > 0):
        raise DrawingError("Check the sight distance and keep the lane offset below the radius.")
    r = radius - lane
    if length >= stop:
        return radius - r * math.cos(stop / (2 * r))
    half = length / (2 * r)
    return radius - r * math.cos(half) + (stop - length) / 2 * math.sin(half)


# --------------------------------------------------------------------------- #
# In height
# --------------------------------------------------------------------------- #


@dataclass
class Bend:
    """One change of gradient."""

    at: float
    level: float
    before: float  # gradients, rise per metre
    after: float
    length: float = 0.0
    lamps: bool = False  # shorter than the headlights need, only for a lit street

    @property
    def summit(self) -> bool:
        return self.before > self.after


def bend_length(change: float, summit: bool, stop: float, speed: int) -> float:
    """Length of a vertical curve so that a driver sees far enough. 0: none is needed."""
    n = abs(change)
    free, least = next((a / 100, b) for v, a, b in LEAST if v >= min(speed, 100))
    if n <= free + 1e-9:
        return 0.0
    k = 4.4 if summit else 1.5 + 0.035 * stop
    long = n * stop ** 2 / k
    if long < stop:
        long = 2 * stop - k / n
    return max(float(least), 5 * math.ceil(long / 5 - 1e-6))


@dataclass
class Levels:
    at: np.ndarray  # chainages where the gradient changes, with both ends
    level: np.ndarray
    bends: list[Bend]

    def __call__(self, s) -> np.ndarray:
        s = np.asarray(s, float)
        z = np.interp(s, self.at, self.level)
        for b in self.bends:
            if b.length:
                x = b.length / 2 - np.abs(s - b.at)
                z = z + np.where(x > 0, (b.after - b.before) / (2 * b.length) * x * x, 0.0)
        return z

    def slope(self, s) -> np.ndarray:
        s = np.asarray(s, float)
        g = np.diff(self.level) / np.diff(self.at)
        out = g[np.clip(np.searchsorted(self.at, s, "right") - 1, 0, len(g) - 1)]
        for b in self.bends:
            if b.length:
                u = (s - b.at) / b.length + 0.5
                out = np.where((u > 0) & (u < 1), b.before + (b.after - b.before) * u, out)
        return out


def _levels(at, level, speeds: Callable, rules: Rules) -> tuple[Levels, float]:
    """Curves at each change of gradient, and by how much they do not fit."""
    g = np.diff(level) / np.diff(at)
    bends, miss = [], 0.0
    for i in range(1, len(at) - 1):
        v = speeds(at[i])
        b = Bend(float(at[i]), float(level[i]), float(g[i - 1]), float(g[i]))
        b.length = bend_length(b.after - b.before, b.summit, rules.stop(v), v)
        bends.append(b)
    for _ in range(2):
        half = np.array([0.0, *(b.length / 2 for b in bends), 0.0])
        over = half[1:] + half[:-1] - np.diff(at)
        if (over <= 1e-6).all() or not rules.kind.town:
            break
        # A lit street may have shorter dips (IRC 86, 9.3.2).
        for i, b in enumerate(bends):
            if not b.summit and max(over[i], over[i + 1]) > 0 and b.length:
                least = next(n for v, _, n in LEAST if v >= speeds(b.at))
                b.lamps, b.length = b.length > least, float(least)
    miss = float(np.clip(over, 0, None).sum())
    return Levels(np.array(at, float), np.array(level, float), bends), miss


def climb(s: np.ndarray, ground: np.ndarray, target: np.ndarray, ends: tuple[float, float],
          speeds, rules: Rules) -> tuple[Levels, float]:
    """Fit gradients and curves to target levels by weighted squared error."""
    try:
        s, ground, target, ends = (np.asarray(a, float) for a in (s, ground, target, ends))
    except (TypeError, ValueError, OverflowError) as exc:
        raise DrawingError("Give numeric chainages and levels along the road.") from exc
    if (s.ndim != 1 or len(s) < 2 or ground.shape != s.shape or target.shape != s.shape
            or ends.shape != (2,) or not np.isfinite(np.r_[s, ground, target, ends]).all()
            or s[0] != 0 or (np.diff(s) <= 0).any()):
        raise DrawingError("Give increasing chainages from zero and a level at each one.")
    length = float(s[-1])
    least = 0.003 if rules.kind.town else 0.0  # kerbed roads must drain along the kerb
    apart = 75 if rules.steep else 60 if rules.kind.town else 150
    last = None
    for steepest in dict.fromkeys(rules.kind.grade[rules.land]):
        space = apart
        while True:
            got = _path(s, target, ends, steepest / 100, least, min(space, length))
            if got is None:
                break
            made, miss = _levels(*got, speeds, rules)
            if miss <= 1e-6:
                return _polish(s, target, made, speeds, rules, steepest / 100, least), steepest
            last = made
            if space >= length:
                break
            space *= 1.35
    if last is None:
        need = abs(ends[1] - ends[0]) / length * 100
        if need < 100 * least:
            raise DrawingError("The end levels leave too little room for the minimum drainage "
                               "gradient. Check the end levels or lengthen the road.")
        raise DrawingError(
            f"The ground climbs too steeply for this road. Between the ends alone it is "
            f"{need:.1f}%, and {rules.kind.grade[rules.land][1]:g}% is allowed. Choose a longer "
            "line, or a smaller class of road.")
    raise DrawingError("The ground changes too quickly for this speed. Choose a lower speed.")


def _path(s, target, ends, steepest, least, space):
    """Best chain of straight gradients over a grid of places and levels."""
    length = float(s[-1])
    step = max(length / 400, min(space / 4, 20.0))
    count = max(1, math.ceil(length / step))
    at = np.linspace(0, length, count + 1)
    base = np.interp(at, s, target)
    reach = max(1.0, min(12.0, 0.5 + 1.2 * float(np.abs(
        base - np.interp(at, [0, length], ends)).max())))
    grid = np.linspace(-reach, reach, 61 if reach < 4 else 81)
    level = base[:, None] + grid[None]
    level[0], level[-1] = ends[0], ends[1]
    # Sums over the ground, so the squared gap of any straight costs nothing to know.
    w = np.gradient(s)
    one = [np.r_[0, np.cumsum(w * v)] for v in (
        np.ones_like(s), s, s * s, target, target * s, target * target)]
    cut = np.r_[np.searchsorted(s, at[:-1] - 1e-9), len(s)]
    cost = np.full(level.shape, np.inf)
    back = np.zeros((*level.shape, 2), int)
    cost[0] = np.where(np.arange(len(grid)) == 0, 0.0, np.inf)
    low, far = max(1, math.ceil(space / at[1] - 1e-6)), max(2, math.ceil(max(
        900, 4 * space) / at[1]))
    for j in range(low, count + 1):
        for i in range(max(0, j - far), j - low + 1):
            if not np.isfinite(cost[i]).any() or 0 < count - j < low:
                continue
            d = at[j] - at[i]
            a, b = level[i][:, None], level[j][None]
            g = (b - a) / d
            n, x, xx, z, zx, zz = (v[cut[j] if j < count else -1] - v[cut[i]] for v in one)
            # The straight is a + g (x - at[i]).
            c = a - g * at[i]
            err = c * c * n + 2 * c * g * x + g * g * xx - 2 * c * z - 2 * g * zx + zz
            ok = (np.abs(g) <= steepest + 1e-9) & (np.abs(g) >= least - 1e-9)
            total = np.where(ok, cost[i][:, None] + err + 0.02 * length * 0.05, np.inf)
            pick = total.argmin(0)
            value = total[pick, np.arange(len(grid))]
            better = value < cost[j]
            cost[j] = np.where(better, value, cost[j])
            back[j][better] = np.c_[np.full(better.sum(), i), pick[better]]
    k = int(cost[count].argmin())
    if not np.isfinite(cost[count, k]):
        return None
    chain, j = [], count
    while j:
        chain.append((at[j], level[j, k]))
        j, k = back[j, k]
    chain.append((0.0, ends[0]))
    return tuple(np.array(v) for v in zip(*reversed(chain)))


def _polish(s, target, made: Levels, speeds, rules, steepest, least) -> Levels:
    """Small moves of the corners, now with the curves counted, in whole centimetres."""
    w = np.gradient(s)

    def judge(at, level):
        g = np.diff(level) / np.diff(at)
        if (np.abs(g) > steepest + 1e-9).any() or (np.abs(g) < least - 1e-9).any() or (
                np.diff(at) < 30).any():
            return None, np.inf
        got, miss = _levels(at, level, speeds, rules)
        gap = got(s) - target
        return got, np.inf if miss > 1e-6 else float((w * gap * gap).sum())

    at, level = made.at.copy(), made.level.copy()
    inside = range(1, len(at) - 1)
    smooth, start = judge(at, level)
    best, score = made, start
    for i in inside:  # whole metres and centimetres, for the setting out
        for place, z in ((round(at[i]), round(level[i], 2)),):
            a, b = at.copy(), level.copy()
            a[i], b[i] = place, z
            got, value = judge(a, b)
            if value < np.inf:
                at, level, best, score = a, b, got, value
    for size in (0.5, 0.2, 0.1, 0.05, 0.02, 0.01):
        for _ in range(12):
            moved = False
            for i in inside:
                for dx, dz in ((0, size), (0, -size), (10 * size, 0), (-10 * size, 0)):
                    a, b = at.copy(), level.copy()
                    a[i] += round(dx)
                    b[i] = round(b[i] + dz, 2)
                    if (dx and not round(dx)) or not 0 < a[i] < s[-1]:
                        continue
                    got, value = judge(a, b)
                    if value < score - 1e-9:
                        at, level, best, score, moved = a, b, got, value, True
            if not moved:
                break
    return best
