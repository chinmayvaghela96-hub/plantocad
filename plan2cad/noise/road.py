"""Road noise in dB(A), local flat coordinates in metres. Screening study only.

RLS-90 (1990), 4.4.1, emission level on a level reference surface. Propagation here
is independent of RLS. Inverse square power integrated along a uniform finite line
gives angle / perpendicular distance. Sample extra losses at equal angular intervals.
"""

import math
from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np
from shapely.geometry import LineString, box
from shapely.ops import unary_union

from ..model import DrawingError
from ..site.drawing import INK, Drawing

XY = tuple[float, float]
Rect = tuple[float, float, float, float]

# India, Noise Pollution (Regulation and Control) Rules 2000, Schedule and notes 1-2.
# Day 06-22, night 22-06. Only a competent authority can designate a silence zone.
ZONES = {"industrial": (75, 70), "commercial": (65, 55), "residential": (55, 45),
         "silence": (50, 40)}


@dataclass(frozen=True)
class Traffic:
    hourly: float
    heavy_percent: float  # over 2.8 tonnes, RLS-90
    cars_kmh: float
    heavy_kmh: float


@dataclass(frozen=True)
class Road:
    a: XY
    b: XY
    day: Traffic | None = None
    night: Traffic | None = None
    # Isolated road Leq on its perpendicular bisector at grid height, in open conditions.
    measured_day: float | None = None
    measured_night: float | None = None
    offset: float = 25  # assumed horizontal distance to the meter, m
    height: float = 0.5  # RLS-90 source line


@dataclass(frozen=True)
class Building:
    bounds: Rect  # west, south, east, north
    floors: int
    floor_height: float = 3  # assumed equal storeys
    people_per_floor: int = 0  # assumed unoccupied unless supplied
    homes_per_floor: int = 0


@dataclass(frozen=True)
class Barrier:
    a: XY
    b: XY
    height: float


@dataclass(frozen=True)
class Wish:
    bounds: Rect  # outer grid sample centres included
    roads: Sequence[Road]
    buildings: Sequence[Building] = ()
    barriers: Sequence[Barrier] = ()
    proposed: Barrier | None = None
    nx: int = 100
    ny: int = 100
    height: float = 1.5  # assumed outdoor receiver
    pieces: int = 2  # assumed quadrature order per segment, increase near shadow boundaries
    air_db_km: float = 1.9  # ISO 9613-2:1996 Table 2, 500 Hz, 10 C and 70% RH
    porous: bool = False  # assumed hard terrain
    wavelength: float = 0.68  # assumed representative band, 340 m/s at 500 Hz
    reflection: float = 0  # assumed specular energy fraction, 0 switches it off
    limits: tuple[float, float] | None = None  # typed day and night Leq limits


@dataclass(frozen=True)
class Levels:
    day: np.ndarray
    night: np.ndarray
    leq: np.ndarray  # full 24 hours
    ldn: np.ndarray


@dataclass(frozen=True)
class Facade:
    building: int  # both indices start at one
    floor: int
    side: str
    x: float
    y: float
    z: float


@dataclass(frozen=True)
class Exposed:
    people: int
    homes: int


@dataclass(frozen=True)
class Scenario:
    grid: Levels  # [south to north, west to east], NaN inside footprints
    facades: Levels  # same order as Found.points
    above: dict[str, Exposed] | None


@dataclass(frozen=True)
class Found:
    wish: Wish
    x: np.ndarray
    y: np.ndarray
    points: list[Facade]
    existing: Scenario
    proposed: Scenario | None
    grid_gain: Levels | None  # existing minus proposed in dB
    facade_gain: Levels | None


def _number(v: float, name: str, low: float, high: float, whole: bool = False) -> None:
    if (isinstance(v, bool) or not isinstance(v, int if whole else (int, float))
            or not low <= v <= high):
        unit = "whole number" if whole else "number"
        raise DrawingError(f"Enter a {unit} from {low:g} to {high:g} for {name}.")


def emission(t: Traffic) -> float:
    """RLS-90, 4.4.1, Lm(25) plus Dv, dB(A), no gradient or surface corrections."""
    if not isinstance(t, Traffic):
        raise DrawingError("Supply traffic or an open-site measurement for each period.")
    _number(t.hourly, "vehicles per hour", 0.001, 100000)
    _number(t.heavy_percent, "heavy vehicle percentage", 0, 100)
    _number(t.cars_kmh, "car speed in km/h", 30, 130)
    _number(t.heavy_kmh, "heavy vehicle speed in km/h", 30, 80)
    p = t.heavy_percent
    base = 37.3 + 10 * math.log10(t.hourly * (1 + 0.082 * p))
    car = 27.7 + 10 * math.log10(1 + (0.02 * t.cars_kmh) ** 3)
    truck = 23.1 + 12.5 * math.log10(t.heavy_kmh)
    mix = (100 + (10 ** ((truck - car) / 10) - 1) * p) / (100 + 8.23 * p)
    return base + car - 37.3 + 10 * math.log10(mix)


def _coords(seq: Sequence, n: int) -> None:
    if not isinstance(seq, (tuple, list)) or len(seq) != n:
        raise DrawingError(f"Give {n} coordinates in metres.")
    for v in seq:
        _number(v, "a coordinate in metres", -1e7, 1e7)
    if n == 4:
        x, y, r, t = seq
        if min(r - x, t - y) < 0.01 or max(r - x, t - y) > 10000:
            raise DrawingError("Give a rectangle from south-west to north-east, 0.01 to 10000 m.")


def _validate(w: Wish) -> None:
    if not isinstance(w, Wish):
        raise DrawingError("Supply the road map settings.")
    _coords(w.bounds, 4)
    for v, name, low, high in ((w.nx, "columns", 2, 500), (w.ny, "rows", 2, 500),
                               (w.pieces, "angular pieces", 1, 101)):
        _number(v, name, low, high, True)
    _number(w.height, "receiver height", 0.01, 500)
    _number(w.air_db_km, "air loss in dB/km", 0, 100)
    _number(w.wavelength, "wavelength in metres", 0.01, 20)
    _number(w.reflection, "reflected energy fraction", 0, 1)
    if not isinstance(w.porous, bool):
        raise DrawingError("Choose hard or porous ground.")
    if w.limits is not None:
        if not isinstance(w.limits, (list, tuple)) or len(w.limits) != 2:
            raise DrawingError("Give both day and night limits in dB(A).")
        for limit in w.limits:
            _number(limit, "the noise limit in dB(A)", 0, 200)
    for items, kind, cap in ((w.roads, Road, 200), (w.buildings, Building, 1000),
                             (w.barriers, Barrier, 100), ((w.proposed,) if w.proposed is not None
                                                         else (), Barrier, 1)):
        if (not isinstance(items, (list, tuple)) or len(items) > cap
                or any(not isinstance(item, kind) for item in items)):
            raise DrawingError(f"Give a list of at most {cap} {kind.__name__.lower()} objects.")
    if not w.roads:
        raise DrawingError("Add at least one road segment.")
    lines = (*w.roads, *w.barriers, *((w.proposed,) if w.proposed else ()))
    for line in lines:
        _coords(line.a, 2)
        _coords(line.b, 2)
        if not 0.001 <= math.dist(line.a, line.b) <= 100000:
            raise DrawingError("Use separate endpoints between 0.001 and 100000 m apart.")
        _number(line.height, "source or barrier height", 0.01, 500)
    for road in w.roads:
        _number(road.offset, "meter offset", 0.01, 10000)
        for level, traffic in ((road.measured_day, road.day), (road.measured_night, road.night)):
            if level is None:
                emission(traffic)
            else:
                _number(level, "measured Leq in dB(A)", 0, 200)
    shapes = []
    for b in w.buildings:
        _coords(b.bounds, 4)
        _number(b.floors, "floors", 1, 150, True)
        _number(b.floor_height, "floor height", 1, 20)
        for count in (b.people_per_floor, b.homes_per_floor):
            _number(count, "people or homes per floor", 0, 100000, True)
        shapes.append(box(*b.bounds))
    if shapes:
        blocks = unary_union(shapes)
        if blocks.area < sum(p.area for p in shapes) * (1 - 1e-10):
            raise DrawingError("Separate overlapping building footprints.")
        if any(LineString([r.a, r.b]).relate_pattern(blocks, "T********") for r in w.roads):
            raise DrawingError("Move roads outside building footprints.")
    receivers = w.nx * w.ny + 4 * sum(b.floors for b in w.buildings)
    rays = receivers * w.pieces * len(w.roads)
    if (receivers > 100000 or rays > 12000000 or receivers * len(shapes) > 25000000
            or (w.reflection and rays * len(shapes) > 5000000)):
        raise DrawingError("Reduce the grid, buildings or angular pieces, or turn off reflections.")
    rects = [w.bounds, *(b.bounds for b in w.buildings)]
    coords = [point for rect in rects for point in (rect[:2], rect[2:])]
    for line in lines:
        coords.extend([line.a, line.b])
    if any(max(axis) - min(axis) > 100000 for axis in zip(*coords)):
        raise DrawingError("Keep the map and roads within a 100 km study area.")


def _faces(w: Wish) -> list[Facade]:
    faces = []
    for i, b in enumerate(w.buildings, 1):
        x, y, r, t = b.bounds
        for floor in range(1, b.floors + 1):
            z = (floor - 0.5) * b.floor_height
            for side, a, c in (("W", x, (y+t)/2), ("E", r, (y+t)/2),
                               ("S", (x+r)/2, y), ("N", (x+r)/2, t)):
                faces.append(Facade(i, floor, side, a, c, z))
    return faces


def _rays(w: Wish, x: np.ndarray, y: np.ndarray, z: np.ndarray,
          roads: Sequence[Road]) -> tuple:
    """Equal shares of the exact line integral, at their angular midpoints."""
    ax, ay, bx, by, h = np.array([(*r.a, *r.b, r.height) for r in roads], float).T
    length = np.hypot(bx-ax, by-ay)
    u, v = (bx-ax)/length, (by-ay)/length
    dx, dy = ax-x[:, None], ay-y[:, None]
    start = dx*u + dy*v
    end = start + length
    rho = np.hypot(dx*v - dy*u, h-z[:, None])
    if np.any((rho < 1e-8) & (start <= 0) & (end >= 0)):
        raise DrawingError("Move a receiver off the source line or change its height.")
    dot = rho*rho + start*end
    angle = np.arctan2(length*rho, dot)
    # On the extension of the line the integral reduces to a difference of reciprocals.
    axial = rho < 1e-8
    weight = np.divide(angle, rho, out=length/np.where(axial, dot, 1), where=~axial)
    f = (np.arange(w.pieces) + 0.5)/w.pieces
    theta = angle[..., None]*f
    sine = np.sin(theta)
    denom = rho[..., None]*np.cos(theta) - start[..., None]*sine
    dist = np.divide((rho*rho+start*start)[..., None]*sine, denom,
                     out=np.zeros_like(theta), where=~axial[..., None])
    if axial.any():
        part = (end-start)[axial, None]*f
        dist[axial] = part*start[axial, None]/(end[axial, None] - part)
    sx, sy = ax[:, None]+u[:, None]*dist, ay[:, None]+v[:, None]*dist
    return sx, sy, np.broadcast_to(h[:, None], sx.shape), weight[..., None]/w.pieces


def _loss(w: Wish, d: np.ndarray, z: np.ndarray, h: np.ndarray) -> np.ndarray:
    loss = d * (w.air_db_km / 1000)
    if w.porous:
        # ISO 9613-2:1996, 7.3.2, flat porous terrain, A-weighted alternative.
        loss += np.maximum(0, 4.8 - (z+h)/d*(17+300/d))
    return 10 ** (-loss/10)


def _strength(w: Wish) -> np.ndarray:
    result = []
    for r in w.roads:
        factor = None
        if r.measured_day is not None or r.measured_night is not None:
            half = math.dist(r.a, r.b)/2
            ref = Road((-half, 0), (half, 0), height=r.height)
            x, _, h, weight = _rays(w, np.array([0]), np.array([r.offset]),
                                     np.array([w.height]), [ref])
            d = np.sqrt(x*x + r.offset**2 + (h-w.height)**2)
            factor = np.sum(weight*_loss(w, d, w.height, h))
        # An infinite line integrates to pi / distance at the 25 m emission reference.
        result.append([10**(emission(t)/10)*25/math.pi if m is None else 10**(m/10)/factor
                       for t, m in ((r.day, r.measured_day), (r.night, r.measured_night))])
    return np.array(result)


def _screen(x: np.ndarray, y: np.ndarray, z: np.ndarray, sx: np.ndarray,
            sy: np.ndarray, h: np.ndarray, wall: Barrier) -> np.ndarray:
    """Extra metres on the shortest detour round a thin vertical screen."""
    ax, ay = wall.a
    bx, by = wall.b
    dx, dy = sx-x, sy-y
    ex, ey = bx-ax, by-ay
    det = dx*ey - dy*ex
    t = np.divide((ax-x)*ey-(ay-y)*ex, det, out=np.zeros_like(dx), where=det != 0)
    u = np.divide((ax-x)*dy-(ay-y)*dx, det, out=np.zeros_like(dx), where=det != 0)
    hit = (t > 0) & (t < 1) & (u >= 0) & (u <= 1) & (z+t*(h-z) < wall.height)
    extra = np.zeros_like(dx)
    if hit.any():
        a, b, c, p, q, r, f = (v[hit] for v in np.broadcast_arrays(x, y, z, sx, sy, h, t))
        length = np.hypot(p-a, q-b)
        top = np.hypot(length*f, wall.height-c) + np.hypot(length*(1-f), wall.height-r)
        left = np.hypot(a-ax, b-ay) + np.hypot(p-ax, q-ay)
        right = np.hypot(a-bx, b-by) + np.hypot(p-bx, q-by)
        side = np.hypot(np.minimum(left, right), c-r)
        extra[hit] = np.minimum(top, side) - np.hypot(length, c-r)
    return extra


def _corners(x: np.ndarray, y: np.ndarray, a: np.ndarray, b: np.ndarray,
             p: np.ndarray, q: np.ndarray) -> tuple:
    """Clockwise and anticlockwise limits of a rectangle as seen from outside."""
    near_x = np.where(x <= a, a, p)
    near_y = np.where(y <= b, b, q)
    return (np.where(y <= b, p, np.where(y >= q, a, near_x)),
            np.where(x <= a, b, np.where(x >= p, q, near_y)),
            np.where(y <= b, a, np.where(y >= q, p, near_x)),
            np.where(x <= a, q, np.where(x >= p, b, near_y)))


def _shadows(w: Wish, x: np.ndarray, y: np.ndarray, z: np.ndarray, sx: np.ndarray,
             sy: np.ndarray, h: np.ndarray) -> np.ndarray:
    """Sort incoming directions once per receiver. Only test rays in each roof's sector."""
    extra = np.zeros_like(sx)
    if not w.buildings:
        return extra
    a, b, p, q, roof = np.array([(*s.bounds, s.floor_height*s.floors)
                                for s in w.buildings], float).T
    n = len(x)
    angle = np.arctan2(sy-y, sx-x).reshape(n, -1)
    width = angle.shape[1]
    order = np.argsort(angle, axis=1)
    # A gap between rows permits one vectorised binary search across all receivers.
    offset = 8*np.arange(n)[:, None]
    sorted_angles = (np.take_along_axis(angle, order, axis=1) + offset).ravel()
    rx, ry = x.reshape(n, 1), y.reshape(n, 1)
    cx, cy, dx, dy = _corners(rx, ry, a, b, p, q)
    lo = np.arctan2(cy-ry, cx-rx)
    hi = np.arctan2(dy-ry, dx-rx)
    start = np.searchsorted(sorted_angles, (lo+offset).ravel(), side="right")
    stop = np.searchsorted(sorted_angles, (hi+offset).ravel())
    counts = np.maximum(0, stop-start + width*(lo > hi).ravel())
    # Sector straddling the negative x axis wraps within its own receiver row.
    # Dense rows of distant buildings can overlap in angle. Bound the working set
    # before gathering the ray/roof pairs, even for a high quadrature order.
    if counts.sum() > 150000:
        if n == 1:
            raise DrawingError("Reduce the number of buildings or angular pieces on this map.")
        for part in (slice(None, n//2), slice(n//2, None)):
            extra[part] = _shadows(w, x[part], y[part], z[part], sx[part], sy[part], h[part])
        return extra
    ids = np.repeat(np.arange(counts.size), counts)
    if not ids.size:
        return extra
    i, j = np.divmod(ids, len(a))
    at = np.arange(len(ids)) + (start - np.cumsum(counts) + counts)[ids]
    at -= width*(at >= (i+1)*width)
    ray = i*width + order.ravel()[at]
    u, v = rx.ravel()[i], ry.ravel()[i]
    tx, ty = sx.ravel()[ray], sy.ravel()[ray]
    vx, vy = tx-u, ty-v
    # Clip each ray to the footprint in plan.
    with np.errstate(divide="ignore", invalid="ignore"):
        x0, x1 = (a[j]-u)/vx, (p[j]-u)/vx
        y0, y1 = (b[j]-v)/vy, (q[j]-v)/vy
    enter = np.maximum(np.minimum(x0, x1), np.minimum(y0, y1))
    leave = np.minimum(np.maximum(x0, x1), np.maximum(y0, y1))
    rz, tz = z.ravel()[i], h.ravel()[ray]
    hit = ((leave > 1e-10) & (enter < 1-1e-10) & (enter < leave)
           & (roof[j] > rz + np.where(rz < tz, enter, leave)*(tz-rz)))
    hit = np.flatnonzero(hit)
    if not hit.size:
        return extra
    ray, j, ids, i, enter, leave = (val[hit] for val in (ray, j, ids, i, enter, leave))
    u, v, rz = rx.ravel()[i], ry.ravel()[i], z.ravel()[i]
    tx, ty, tz = sx.ravel()[ray], sy.ravel()[ray], h.ravel()[ray]
    height = roof[j]
    length = np.sqrt((tx-u)**2+(ty-v)**2)
    # The taut vertical path follows the roof between its two edges when both ends
    # lie below it. From above the roof only the far edge is needed.
    first = np.where(rz > height, leave, enter)
    last = np.where(tz > height, enter, leave)
    over = (np.sqrt((length*first)**2+(height-rz)**2) + length*(last-first)
            + np.sqrt((length*(1-last))**2+(height-tz)**2))
    # The two horizontal paths use opposite tangents from the two viewpoints.
    ex, ey, fx, fy = _corners(tx, ty, a[j], b[j], p[j], q[j])

    def around(lx, ly, mx, my):
        gx, gy = lx.ravel()[ids], ly.ravel()[ids]
        return (np.sqrt((gx-u)**2+(gy-v)**2) + abs(gx-mx) + abs(gy-my)
                + np.sqrt((mx-tx)**2+(my-ty)**2))

    side = np.minimum(around(cx, cy, fx, fy), around(dx, dy, ex, ey))
    difference = np.minimum(over, np.sqrt(side**2+(rz-tz)**2))-np.sqrt(length**2+(rz-tz)**2)
    np.maximum.at(extra.ravel(), ray, difference)
    return extra


def _power(w: Wish, extra: np.ndarray) -> np.ndarray:
    # Maekawa (1968), noise reduction chart, Tatge (1973) fit
    # 10 log10(3 + 20 N) in shadow, Fresnel number N = 2 delta / wavelength.
    return np.where(extra > 0, 1/(3+40*extra/w.wavelength), 1)


def _sum(weight: np.ndarray, strength: np.ndarray) -> np.ndarray:
    return np.sum(weight.sum(axis=2)[:, :, None]*strength, axis=1)


def _direct(w: Wish, x: np.ndarray, y: np.ndarray, z: np.ndarray,
            strength: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    sx, sy, h, weight = _rays(w, x, y, z, w.roads)
    x, y, z = x[:, None, None], y[:, None, None], z[:, None, None]
    d = np.sqrt((sx-x)**2+(sy-y)**2+(h-z)**2)
    free = weight*_loss(w, d, z, h)
    extra = _shadows(w, x, y, z, sx, sy, h)
    for wall in w.barriers:
        np.maximum(extra, _screen(x, y, z, sx, sy, h, wall), out=extra)
    before = _sum(free*_power(w, extra), strength)
    after = None
    if w.proposed:
        np.maximum(extra, _screen(x, y, z, sx, sy, h, w.proposed), out=extra)
        after = _sum(free*_power(w, extra), strength)
    return before, after


def _reflect(w: Wish, x: np.ndarray, y: np.ndarray, z: np.ndarray, strength: np.ndarray,
             existing: np.ndarray, new: np.ndarray | None) -> None:
    """Single specular image. Keep only bounces on a finite wall with two clear legs."""
    for block in w.buildings:
        a, b, c, d = block.bounds
        for axis, face, sign, low, high in ((0, a, -1, b, d), (0, c, 1, b, d),
                                           (1, b, -1, a, c), (1, d, 1, a, c)):
            take = ((x, y)[axis]-face)*sign > 0
            if not take.any():
                continue
            active, roads = [], []
            for i, r in enumerate(w.roads):
                start, end = r.a, r.b
                s, t = (start[axis]-face)*sign, (end[axis]-face)*sign
                if max(s, t) <= 0:
                    continue
                if min(s, t) < 0:
                    cut = tuple(u+(v-u)*s/(s-t) for u, v in zip(start, end))
                    start, end = (cut, end) if s < 0 else (start, cut)
                active.append(i)
                roads.append(Road(start, end, height=r.height))
            if not active:
                continue
            # Mirror receivers into the building, then unfold at the point of incidence.
            xy = [x[take], y[take]]
            xy[axis] = 2*face-xy[axis]
            sx, sy, h, weight = _rays(w, *xy, z[take], roads)
            ix, iy, iz = (p[:, None, None] for p in (*xy, z[take]))
            start, end = (ix, iy)[axis], (sx, sy)[axis]
            f = (face-start)/(end-start)
            bx, by, bz = ix+f*(sx-ix), iy+f*(sy-iy), iz+f*(h-iz)
            along = (by, bx)[axis]
            mask = (along >= low) & (along <= high) & (bz <= block.floors*block.floor_height)
            if not mask.any():
                continue
            distance = np.sqrt((sx-ix)**2+(sy-iy)**2+(h-iz)**2)
            power = w.reflection*weight*_loss(w, distance, iz, h)
            clear = mask.copy()
            trial = mask.copy()
            bounce = [p[mask, None, None] for p in (bx, by, bz)]
            for leg in ((x[take, None, None], y[take, None, None], iz), (sx, sy, h)):
                ends = [np.broadcast_to(p, mask.shape)[mask, None, None] for p in leg]
                open_path = _shadows(w, *ends, *bounce) == 0
                for wall in w.barriers:
                    open_path &= _screen(*ends, *bounce, wall) == 0
                clear[mask] &= open_path.ravel()
                if w.proposed:
                    trial[mask] &= (_screen(*ends, *bounce, w.proposed) == 0).ravel()
            existing[take] += _sum(power*clear, strength[active])
            if new is not None:
                new[take] += _sum(power*clear*trial, strength[active])


def _levels(power: np.ndarray) -> Levels:
    day, night = power[..., 0], power[..., 1]
    # US EPA 550/9-74-004 (1974), day-night sound level, 22-07,
    # +10 dB. Assume the 06-07 hour has the mean Indian daytime traffic.
    return Levels(*(10*np.log10(v) for v in (
        day, night, (16*day+8*night)/24, (15*day+10*(day+8*night))/24)))


def _gain(a: Levels, b: Levels) -> Levels:
    return Levels(a.day-b.day, a.night-b.night, a.leq-b.leq, a.ldn-b.ldn)


def _scenario(w: Wish, power: np.ndarray) -> Scenario:
    count = w.nx*w.ny
    grid = _levels(power[:count].reshape(w.ny, w.nx, 2))
    levels = _levels(power[count:])
    above = None
    if w.limits is not None:
        above = {}
        day = (levels.day.reshape(-1, 4).max(axis=1) > w.limits[0])
        night = (levels.night.reshape(-1, 4).max(axis=1) > w.limits[1])
        floors = [b for b in w.buildings for _ in range(b.floors)]
        for key, flag in (("day", day), ("night", night), ("either", day | night)):
            occupied = [b for b, exceeds in zip(floors, flag) if exceeds]
            above[key] = Exposed(sum(b.people_per_floor for b in occupied),
                                 sum(b.homes_per_floor for b in occupied))
    return Scenario(grid, levels, above)


def solve(wish: Wish, progress: Callable[[float], bool | None] | None = None) -> Found:
    """Grid and facades with and without a trial wall. Return False from progress to stop."""
    w = wish
    _validate(w)
    if progress is not None and not callable(progress):
        raise DrawingError("Give a function to report progress or omit it.")
    west, south, east, north = w.bounds
    xs, ys = np.linspace(west, east, w.nx), np.linspace(south, north, w.ny)
    xx, yy = np.meshgrid(xs, ys)
    outside = np.ones(xx.shape, bool)
    for building in w.buildings:
        a, b, c, d = building.bounds
        outside[(ys >= b) & (ys <= d), :] &= (xs < a) | (xs > c)
    if not outside.any():
        raise DrawingError("Extend the grid to include points outside the buildings.")
    faces = _faces(w)
    rx = np.r_[xx[outside], [p.x for p in faces]]
    ry = np.r_[yy[outside], [p.y for p in faces]]
    rz = np.r_[np.full(outside.sum(), w.height), [p.z for p in faces]]
    source = _strength(w)
    before = np.full((xx.size + len(faces), 2), np.nan)
    after = before.copy()
    indices = np.r_[np.flatnonzero(outside), np.arange(len(faces))+xx.size]
    batch = min(100000//(w.pieces*len(w.roads)), 8000//max(1, len(w.buildings)))
    for start in range(0, len(rx), batch):
        if progress is not None and progress(start/len(rx)) is False:
            raise DrawingError("The noise calculation was stopped.")
        part = slice(start, start+batch)
        x, y, z = rx[part], ry[part], rz[part]
        existing, new = _direct(w, x, y, z, source)
        if w.reflection:
            _reflect(w, x, y, z, source, existing, new)
        before[indices[part]] = existing
        if new is not None:
            after[indices[part]] = new
    for values in (before, after) if w.proposed else (before,):
        powers = values[indices]
        if not np.all(np.isfinite(powers) & (powers > 0)):
            raise DrawingError("Reduce the map extent or check the air loss and meter distance.")
    if progress is not None:
        progress(1.0)
    base = _scenario(w, before)
    if w.proposed is None:
        return Found(w, xs, ys, faces, base, None, None, None)
    proposed = _scenario(w, after)
    return Found(w, xs, ys, faces, base, proposed, _gain(base.grid, proposed.grid),
                 _gain(base.facades, proposed.facades))


# Drawing colours, independent of legal zones. Five dB intervals on a fixed scale.
_BANDS = ("#d8eef7", "#a7d8dc", "#80c9b0", "#b6db8b", "#f1e37a", "#f8b961",
          "#ed8359", "#d95553", "#963968", "#592c58")
_NAMES = {"day": "Day Leq", "night": "Night Leq", "leq": "24 h Leq", "ldn": "Ldn"}


def _bands(out: Drawing, f: Found, grid: np.ndarray, gain: bool) -> None:
    """Join neighbouring cells of the same band, keeping holes where samples are missing."""
    x0, y0, x1, y1 = f.wish.bounds
    x = np.r_[x0, (f.x[:-1]+f.x[1:])/2, x1]
    y = np.r_[y0, (f.y[:-1]+f.y[1:])/2, y1]
    cuts = np.arange(1, 18, 2) if gain else np.arange(40, 85, 5)
    bands = np.searchsorted(cuts, grid, side="right")
    bands[np.isnan(grid)] = -1
    colors = _BANDS[::-1] if gain else _BANDS
    size = max(x1-x0, y1-y0)
    step = size/28
    left = x1+step
    out.text((left, y1), "Gain, dB" if gain else "Level, dB(A)", "LEGEND", 2.6,
             align="left", bold=True)
    for i, color in enumerate(colors):
        parts = []
        for j, line in enumerate(bands == i):
            changes = np.flatnonzero(np.diff(np.r_[False, line, False]))
            for a, b in changes.reshape(-1, 2):
                parts.append(box(x[a], y[j], x[b], y[j+1]))
        if parts:
            out.area(unary_union(parts), f"BAND-{i+1:02}", color)
        bottom = y1-(i+1.5)*step
        out.area(box(left, bottom, left+step, bottom+0.65*step), "LEGEND", color)
        label = (f"< {cuts[0]}" if i == 0 else f">= {cuts[-1]}" if i == len(cuts)
                 else f"{cuts[i-1]} to < {cuts[i]}")
        out.text((left+1.3*step, bottom+0.33*step), label, "LEGEND", 2.2, align="left")


def _tables(out: Drawing, f: Found, scenario: Scenario) -> None:
    if f.wish.limits is not None:
        day, night = f.wish.limits
        rows = []
        for name, data in (("Existing", f.existing), ("Proposed", f.proposed)):
            if data:
                for period, n in data.above.items():
                    rows.append([name, period, n.people, n.homes])
        out.table(f"Above {day:g} day or {night:g} night, dB(A)",
                  ["Case", "Period", "People", "Homes"], rows)
        out.notes.append("Each floor counts once at its loudest face. Counts use the occupancy "
                         "entered per floor, which defaults to zero.")
    if not f.points:
        return
    title = "Existing" if scenario is f.existing else "Proposed"
    for name, values in ((f"{title} facades in dB(A)", scenario.facades),
                          ("Reduction at facades in dB", f.facade_gain)):
        if values is not None:
            out.table(name, ["Block", "Floor", "Face", "Z (m)", "Day", "Night", "24 h", "Ldn"],
                      [[p.building, p.floor, p.side, f"{p.z:g}",
                        *(f"{getattr(values, k)[i]:.1f}" for k in _NAMES)]
                       for i, p in enumerate(f.points)])


def draw(found: Found, metric: str = "day", case: str = "existing") -> Drawing:
    """Draw existing or proposed levels, or gain, for day, night, leq or ldn."""
    if (not isinstance(found, Found) or not isinstance(metric, str) or metric not in _NAMES
            or not isinstance(case, str) or case not in ("existing", "proposed", "gain")):
        raise DrawingError("Choose an existing, proposed or gain map and day, night, leq or ldn.")
    if case != "existing" and found.proposed is None:
        raise DrawingError("Add a proposed barrier to draw this comparison.")
    w = found.wish
    scenario = found.existing if case == "existing" else found.proposed
    gain = case == "gain"
    values = getattr(found.grid_gain if gain else scenario.grid, metric)
    x0, y0, x1, y1 = w.bounds
    size = max(x1-x0, y1-y0)
    out = Drawing((x0, min(y0, y1-0.43*size), x1+0.2*size, y1+0.025*size),
                  f"Road noise / {_NAMES[metric]} / {case}", signs=["Acoustical engineer"])
    _bands(out, found, values, gain)
    frame = box(*w.bounds)
    for i, block in enumerate(w.buildings, 1):
        shape = frame.intersection(box(*block.bounds))
        if shape.area > 0:
            out.area(shape, "BUILDINGS", "#f2f3f5", INK)
            out.label(shape, [(str(i), 2.1, True)], "BLOCK-NUMBER")
    for line in (*w.roads, *w.barriers, *((w.proposed,) if w.proposed and case != "existing"
                                         else ())):
        part = frame.intersection(LineString([line.a, line.b]))
        if part.length:
            if isinstance(line, Road):
                out.line(part.coords, "ROAD-EDGE", "#ffffff", 1.2)
                out.line(part.coords, "ROADS", INK, 0.55)
            elif line is w.proposed:
                out.line(part.coords, "PROPOSED", "#112cc1", 0.9, dash=True)
            else:
                out.line(part.coords, "BARRIERS", "#34225b", 0.85)
    out.line(frame.exterior.coords, "MAP-FRAME", INK, 0.18)
    unit = "dB" if gain else "dB(A)"
    out.check(None, f"Grid at {w.height:g} m, {np.nanmin(values):.1f} to "
              f"{np.nanmax(values):.1f} {unit}", "Outdoor estimates at sample centres")
    _tables(out, found, scenario)
    measured = sum(m is not None for r in w.roads for m in (r.measured_day, r.measured_night))
    out.notes += [
        f"{w.nx} by {w.ny} samples. Bands follow the nearest sample. White gaps have no outdoor "
        "sample. Dark lines with white edges show road centrelines. Purple lines show barriers.",
        f"{measured} of {2*len(w.roads)} road periods use isolated measurements. Other periods "
        "use RLS-90 emissions for level roads. Horns, two-wheelers and autos have no own class.",
        "Day is 06-22 and night 22-06. Ldn adds 10 dB from 22-07 using day traffic for 06-07.",
        f"Assumed {'porous' if w.porous else 'hard'} flat ground, {w.air_db_km:g} dB/km in air, "
        f"{w.wavelength:g} m wavelength, reflected energy {100*w.reflection:g}% (one bounce).",
        f"Each segment uses {w.pieces} angular samples. Increase for narrow screens. Only the "
        "strongest screen on a ray counts. Check against local measurements.",
        "Have an acoustical engineer check the model and the local authority confirm the zone.",
    ]
    if w.proposed:
        out.notes.append(f"The trial adds a {w.proposed.height:g} m wall, dashed blue on the "
                         "proposed and gain maps. Gain is existing minus proposed.")
    return out
