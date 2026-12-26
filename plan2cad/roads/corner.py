"""Can a vehicle get round a corner? The best line for it between the kerbs of two streets.

The rear axle follows a straight, an easement, an arc, an easement and a straight. All of that is
tried for several places in both streets and several radii; what the body sweeps is compared with
the kerbs. The kerb radius that a corner needs follows from the same lines.
"""

import math
from dataclasses import dataclass

import numpy as np
import shapely
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, box

from ..model import DrawingError
from . import swept

FAR = 200.0  # metres, longer than any vehicle and curve here


@dataclass(frozen=True)
class Corner:
    wide_in: float
    wide_out: float
    angle: float  # degrees between the two directions of travel, left turn positive
    kerb: float = 3.0  # radius of the kerb
    crossing: bool = False  # both streets go on, otherwise it is a bend
    whole: bool = False  # the vehicle may use the whole street, not only its own left half


@dataclass
class Found:
    sweep: swept.Sweep
    blocks: dict[str, Polygon]
    gap: float  # smallest distance to a kerb, negative when it is crossed
    radius: float
    kerb_needed: float | None
    tried: int


def _strip(wide: float, angle: float, back: float, ahead: float) -> Polygon:
    c, s = math.cos(angle), math.sin(angle)
    return Polygon([(c * a - s * o, s * a + c * o) for a, o in (
        (-back, -wide / 2), (ahead, -wide / 2), (ahead, wide / 2), (-back, wide / 2))])


def blocks(corner: Corner, kerb: float, reach: float) -> dict[str, Polygon]:
    """The land beside the streets, with the kerb rounded, around the corner."""
    turn = math.radians(corner.angle)
    a = _strip(corner.wide_in, 0, FAR, FAR if corner.crossing else 0)
    b = _strip(corner.wide_out, turn, FAR if corner.crossing else 0, FAR)
    street = a.union(b)
    if not corner.crossing:  # the outer kerbs of a bend run on until they meet
        side = -math.copysign(1, turn)
        p = np.array([0, side * corner.wide_in / 2])
        n = np.array([-math.sin(turn), math.cos(turn)]) * side * corner.wide_out / 2
        d = np.array([math.cos(turn), math.sin(turn)])
        t = (p - n)[1] / d[1] if abs(d[1]) > 1e-9 else 0.0
        meet = n + d * t if abs(d[1]) > 1e-9 else p
        street = street.union(shapely.convex_hull(shapely.MultiPoint([(0, 0), p, n, meet])))
        street = shapely.make_valid(street)
    land = box(-FAR / 2, -FAR / 2, FAR / 2, FAR / 2).difference(street)
    if kerb:
        land = land.buffer(-kerb, 32).buffer(kerb, 32)
    land = land.intersection(box(-reach, -reach, reach, reach))
    parts = [p for p in shapely.get_parts(land) if p.geom_type == "Polygon" and p.area > 0.01]
    parts.sort(key=lambda p: p.centroid.distance(shapely.Point(0, 0)))
    return {f"Kerb {n}": p for n, p in enumerate(parts, 1)}


def _ease(turn: float, radius: float, ease: float) -> tuple[swept.Segment, ...]:
    """Easement, arc, easement for a signed angle in radians."""
    size, sign = abs(turn), math.copysign(1, turn)
    k = 1 / radius
    if k * ease >= size:  # there is no room for an arc
        k = size / ease
        return (swept.Segment(ease, 0, sign * k), swept.Segment(ease, sign * k, 0))
    arc = (size - k * ease) / k
    return (swept.Segment(ease, 0, sign * k), swept.Segment(arc, sign * k),
            swept.Segment(ease, sign * k, 0))


def _moved(parts: tuple[swept.Segment, ...]) -> np.ndarray:
    """Where a curve ends that starts at 0,0 to the east. Exact to a millimetre."""
    at, heading = np.zeros(2), 0.0
    for s in parts:
        end = s.curvature if s.end_curvature is None else s.end_curvature
        n = 400
        t = (np.arange(n) + 0.5) / n * s.length
        angle = heading + s.curvature * t + (end - s.curvature) * t * t / (2 * s.length)
        at = at + np.array([np.cos(angle).sum(), np.sin(angle).sum()]) * s.length / n
        heading += (s.curvature + end) / 2 * s.length
    return at


def route(corner: Corner, off_in: float, off_out: float, radius: float, ease: float,
          run: float) -> swept.Route:
    """The line of the rear axle; offsets from the middle of each street, left positive."""
    turn = math.radians(corner.angle)
    parts = _ease(turn, radius, ease)
    d = np.array([math.cos(turn), math.sin(turn)])
    n = np.array([-d[1], d[0]])
    # start + a*x + curve + b*d must lie on the second line: solve for a, the way before the curve.
    end = np.array([0, off_in]) + _moved(parts)
    x = off_out - end @ n  # along n; moving the start by t in x adds t * n[0]
    start = x / n[0]
    first = swept.Pose(start - run, off_in, 0)
    return swept.Route(first, (swept.Segment(run), *parts, swept.Segment(run)))


def solve(vehicle: swept.Vehicle, corner: Corner, clearance: float = 0.3,
          ease: float = 4.0) -> Found:
    for value, low, high, name in (
            (corner.wide_in, 2, 100, "width of the first street"),
            (corner.wide_out, 2, 100, "width of the second street"),
            (corner.kerb, 0, 50, "kerb radius"), (clearance, 0, 5, "clearance"),
            (ease, 0.5, 30, "length to turn the wheel")):
        if not isinstance(value, (int, float)) or not low <= value <= high:
            raise DrawingError(f"The {name} must lie between {low} and {high} m.")
    if not 20 <= abs(corner.angle) <= 135:
        raise DrawingError("The corner must turn between 20 and 135 degrees.")
    unit = vehicle.units[0]
    wide = max(u.width for u in vehicle.units)
    if wide + 2 * clearance > min(corner.wide_in, corner.wide_out):
        raise DrawingError(f"The vehicle is {wide:g} m wide and does not fit in the street with "
                           f"{clearance:g} m free on both sides.")

    def places(street: float) -> list[float]:
        room = (street - wide) / 2 - clearance  # how far from the middle the axle can be
        own = min(street / 4, room)  # the middle of the left half
        if not corner.whole:
            low = min(max(wide / 2, 0), own)  # stays left of the middle if it can
            return sorted({round(v, 4) for v in (low, own, room if room > low else own)})
        return sorted({round(v, 4) for v in np.linspace(-room, room, 5)})

    length = sum(u.length for u in vehicle.units)
    least = unit.radius * 1.001
    run = length + 6
    reach = run + 2.5 * least + max(corner.wide_in, corner.wide_out)
    kerbs = shapely.union_all(list(blocks(corner, corner.kerb, reach).values()))
    best, bodies = None, []
    for radius in (least, least * 1.15, least * 1.4, least * 1.8, least * 2.5):
        # Every line with this radius is the same one, moved. So it is driven only once.
        base = route(corner, 0, 0, radius, ease, run)
        body = swept.drive(vehicle, base, reference="rear", step=0.5).body
        for a in places(corner.wide_in):
            for b in places(corner.wide_out):
                way = route(corner, a, b, radius, ease, run)
                moved = translate(body, way.start.x - base.start.x, a)
                bodies.append(moved)
                gap = _gap(moved, kerbs)
                if best is None or gap > best[0] + 1e-6:
                    best = (gap, way, radius)
    sweep = swept.drive(vehicle, best[1], reference="rear", step=0.15)
    needed = _needed(corner, bodies, clearance, reach)
    return Found(sweep, blocks(corner, corner.kerb, reach), _gap(sweep.body, kerbs), best[2],
                 needed, len(bodies))


def _gap(body, kerbs) -> float:
    """Free distance, or minus the deepest reach over the kerb."""
    over = body.intersection(kerbs)
    if over.area < 1e-6:
        return float(body.distance(kerbs))
    edge = kerbs.boundary
    return -max(shapely.Point(p).distance(edge) for p in shapely.get_coordinates(over))


def _needed(corner: Corner, bodies: list, clearance: float, reach: float) -> float | None:
    """The smallest kerb radius, in steps of 0.25 m, with which one of the lines is free."""
    wide = [b.buffer(clearance) if clearance else b for b in bodies]

    def free(kerb: float) -> bool:
        land = shapely.union_all(list(blocks(corner, kerb, reach).values()))
        return any(b.intersection(land).area < 1e-4 for b in wide)

    if free(0):
        return 0.0
    low, high = 0, 100  # quarter metres
    if not free(high / 4):
        return None
    while high - low > 1:
        mid = (low + high) // 2
        low, high = (low, mid) if free(mid / 4) else (mid, high)
    return high / 4


def line_of(sweep: swept.Sweep) -> LineString:
    return LineString([r.reference for r in sweep.stations])
