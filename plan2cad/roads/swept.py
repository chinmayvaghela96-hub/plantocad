"""Low-speed planar swept paths. Metres, degrees anticlockwise from east, seconds."""

import heapq
import math
from cmath import phase, rect
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from math import atan2, ceil, cos, degrees, pi, radians, sin, sqrt, tan
from time import monotonic

import numpy as np
import shapely as sh
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points

from ..model import DrawingError
from ..site.drawing import Drawing

XY = tuple[float, float]
Obstacles = Mapping[str, BaseGeometry] | Sequence[BaseGeometry]


def _number(x: float, lo: float, hi: float, name: str) -> None:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
        raise DrawingError(f"Enter {name} between {lo:g} and {hi:g}.")


def _xy(z: complex) -> XY:
    return z.real, z.imag


def _wrap(a: float) -> float:
    return math.remainder(a, 2 * pi)


@dataclass(frozen=True)
class Unit:
    """Hitch is signed forward from rear axle. Trailer wheelbase runs to its incoming pin.

    Lock is the inner road wheel angle. Minimum radius is to the rear axle centre.
    Tyre width and the jack-knife warning angle are assumed, change them here.
    """

    length: float
    width: float
    front_overhang: float
    wheelbase: float
    hitch: float
    track: float
    lock: float | None = None
    min_radius: float | None = None
    tyre_width: float = 0.2
    jackknife: float = 90

    def __post_init__(self) -> None:
        for name in ("length", "width", "wheelbase", "track", "tyre_width"):
            _number(getattr(self, name), 0.01, 100, name.replace("_", " "))
        _number(self.front_overhang, 0, 100, "the front overhang")
        _number(self.hitch, -100, 100, "the hitch offset")
        _number(self.jackknife, 0.01, 90, "the articulation limit")
        if self.wheelbase + self.front_overhang > self.length + 1e-10:
            raise DrawingError("Fit the wheelbase and front overhang within the body length.")
        if self.track + self.tyre_width > self.width + 1e-10:
            raise DrawingError("Allow enough body width for the track and tyres.")
        if self.lock is not None:
            _number(self.lock, 0.01, 89.99, "the steering lock")
        if self.min_radius is not None:
            _number(self.min_radius, self.track / 2 + 1e-6, 1e5, "the turning radius")
            if self.lock is not None:
                raise DrawingError("Give either the steering lock or the minimum radius.")

    @property
    def radius(self) -> float:
        if self.min_radius is not None:
            return self.min_radius
        if self.lock is None:
            raise DrawingError("Enter the leading unit's steering lock or minimum radius.")
        return self.wheelbase / tan(radians(self.lock)) + self.track / 2

    @property
    def angle(self) -> float:
        return degrees(atan2(self.wheelbase, self.radius - self.track / 2))


@dataclass(frozen=True)
class Vehicle:
    units: tuple[Unit, ...]
    name: str = "User vehicle"
    source: str = "User dimensions. Confirm with the vehicle's data sheet."

    def __post_init__(self) -> None:
        if (
            not isinstance(self.units, (tuple, list))
            or not 1 <= len(self.units) <= 8
            or not all(isinstance(u, Unit) for u in self.units)
        ):
            raise DrawingError("Give one powered unit and at most seven trailers.")
        object.__setattr__(self, "units", tuple(self.units))
        if self.units[0].lock is None and self.units[0].min_radius is None:
            raise DrawingError("Enter the leading unit's steering lock or minimum radius.")
        if not all(
            isinstance(s, str) and 0 < len(s.strip()) <= 250 for s in (self.name, self.source)
        ):
            raise DrawingError("Enter a short vehicle name and source.")


def presets() -> dict[str, Vehicle]:
    """Editable examples only. No dimensions have been inferred from IRC vehicle classes."""
    note = "Typed example, assumed, change it and confirm with the vehicle's data sheet."
    return {
        "car": Vehicle((Unit(4.5, 1.8, 0.9, 2.7, -0.9, 1.55, 38),), "Passenger car", note),
        "fire": Vehicle(
            (Unit(8.5, 2.5, 1.5, 4.5, -2.5, 2, 40, tyre_width=0.3),), "Indian fire engine", note
        ),
        "refuse": Vehicle(
            (Unit(7.5, 2.4, 1.3, 4, -2.2, 1.95, 38, tyre_width=0.3),), "Refuse truck", note
        ),
    }


@dataclass(frozen=True)
class Pose:
    x: float
    y: float
    heading: float  # tangent for a route, body heading for a unit or planning pose

    def __post_init__(self) -> None:
        _number(self.x, -1e8, 1e8, "the easting")
        _number(self.y, -1e8, 1e8, "the northing")
        _number(self.heading, -1e6, 1e6, "the heading")

    @property
    def point(self) -> complex:
        return complex(self.x, self.y)


@dataclass(frozen=True)
class Segment:
    """Signed travel (negative reverses), curvature in 1/m, linear in signed distance.

    Zero curvature gives a line, constant curvature an arc, two values a clothoid.
    """

    length: float
    curvature: float = 0
    end_curvature: float | None = None

    def __post_init__(self) -> None:
        _number(self.length, -10000, 10000, "the travel distance")
        if abs(self.length) < 1e-9:
            raise DrawingError("Give each path segment a non-zero length.")
        _number(self.curvature, -100, 100, "the curvature")
        if self.end_curvature is not None:
            _number(self.end_curvature, -100, 100, "the final curvature")

    @property
    def last(self) -> float:
        return self.curvature if self.end_curvature is None else self.end_curvature


@dataclass(frozen=True)
class Route:
    start: Pose
    segments: tuple[Segment, ...]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.start, Pose)
            or not isinstance(self.segments, (list, tuple))
            or len(self.segments) > 10000
            or not all(isinstance(s, Segment) for s in self.segments)
        ):
            raise DrawingError("Give a starting pose and up to 10,000 segments.")
        object.__setattr__(self, "segments", tuple(self.segments))

    @property
    def length(self) -> float:
        return sum(abs(s.length) for s in self.segments)


@dataclass(frozen=True)
class Station:
    distance: float
    reference: XY
    tangent: float
    axles: tuple[Pose, ...]  # rear axle of each body
    front: XY
    steering: float
    rate: float | None  # inner wheel degrees/s, None for a discontinuity
    articulation: tuple[float, ...]
    reverse: bool
    offtracking: tuple[float, ...] = ()
    width: float = 0


@dataclass
class Sweep:
    vehicle: Vehicle
    stations: list[Station]
    body: sh.Polygon | sh.MultiPolygon
    wheels: sh.Polygon | sh.MultiPolygon
    peak_steering: float
    over_lock: list[float]
    jackknife: list[tuple[float, int]]  # station and trailer number (first trailer is 1)
    speed: float
    reference: str


def _legs(points: Sequence[XY], reverse: bool, rear: bool) -> list[tuple[float, Segment]]:
    if isinstance(points, np.ndarray) and points.ndim != 2:
        raise DrawingError("Give a two-column array of path points.")
    if not isinstance(points, (list, tuple, np.ndarray)) or not 2 <= len(points) <= 10001:
        raise DrawingError("Give between two and 10,001 path points.")
    pts = []
    for p in points:
        if isinstance(p, np.ndarray):
            p = p.tolist()
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise DrawingError("Give an easting and northing for each path point.")
        pts.append(Pose(*p, 0).point)
    legs = []
    for a, b in zip(pts, pts[1:]):
        direction = phase(a - b if reverse else b - a)
        if rear and legs and abs(_wrap(direction - legs[-1][0])) > 1e-8:
            raise DrawingError("Round rear-axle corners with tangent arcs or clothoids.")
        legs.append((direction, Segment(-abs(b - a) if reverse else abs(b - a))))
    return legs


def _rates(
    units: tuple[Unit, ...], angles: tuple[float, ...], tangent: float, rear_k: float | None
) -> tuple[float, ...]:
    # A pin's transverse velocity is wheelbase times yaw rate. Pass the outgoing
    # hitch velocity, including its rigid rotation, to the next unit.
    velocity = rect(1, tangent)
    rates = []
    for i, (u, a) in enumerate(zip(units, angles)):
        axis = rect(1, a)
        local = velocity * axis.conjugate()
        yaw = rear_k if i == 0 and rear_k is not None else local.imag / u.wheelbase
        rates.append(yaw)
        velocity = axis * complex(local.real, u.hitch * yaw)
    return tuple(rates)


def _step(
    units: tuple[Unit, ...],
    angles: tuple[float, ...],
    t: float,
    h: float,
    k: float,
    end: float,
    rear: bool,
) -> tuple[complex, float, tuple[float, ...]]:
    # Tangent is quadratic in travel. Integrate the coupled no-slip equations by RK4.
    mid = t + h * (3 * k + end) / 8
    finish = t + h * (k + end) / 2

    def stage(rate: tuple[float, ...], step: float, heading: float, curv: float):
        state = tuple(a + step * b for a, b in zip(angles, rate))
        if rear:
            state = (heading, *state[1:])
        return _rates(units, state, heading, curv if rear else None)

    if rear and len(units) == 1:
        result = (finish,)
    else:
        a = _rates(units, angles, t, k if rear else None)
        b = stage(a, h / 2, mid, (k + end) / 2)
        c = stage(b, h / 2, mid, (k + end) / 2)
        d = stage(c, h, finish, end)
        result = tuple(
            x + h * (p + 2 * q + 2 * r + s) / 6 for x, p, q, r, s in zip(angles, a, b, c, d)
        )
    if k == end:
        z = rect(h if not k else 2 * sin(h * k / 2) / k, mid)
    else:
        z = h / 6 * (rect(1, t) + 4 * rect(1, mid) + rect(1, finish))
    return z, finish, result


def _poses(
    units: tuple[Unit, ...], point: complex, angles: tuple[float, ...], rear: bool
) -> tuple[Pose, ...]:
    poses = []
    for i, (u, a) in enumerate(zip(units, angles)):
        axis = rect(1, a)
        if i or not rear:
            point -= u.wheelbase * axis
        poses.append(Pose(*_xy(point), degrees(_wrap(a))))
        point += u.hitch * axis
    return tuple(poses)


def _station(
    units: tuple[Unit, ...],
    point: complex,
    angles: tuple[float, ...],
    t: float,
    rear: bool,
    k: float,
    dist: float,
    reverse: bool,
    previous: Station | None,
    speed: float,
) -> Station:
    u = units[0]
    poses = _poses(units, point, angles, rear)
    front = point + rect(u.wheelbase, t) if rear else point
    delta = math.atan(u.wheelbase * k) if rear else _wrap(t - angles[0])
    steer = degrees(
        atan2(u.wheelbase * sin(delta), u.wheelbase * cos(delta) - u.track / 2 * abs(sin(delta)))
    )
    rate = 0.0
    if previous:
        diff = steer - previous.steering
        if dist > previous.distance:
            rate = diff * speed / (dist - previous.distance)
        elif abs(diff) > 1e-7:
            rate = None
    joints = tuple(degrees(_wrap(a - b)) for a, b in zip(angles, angles[1:]))
    return Station(
        dist, _xy(point), degrees(_wrap(t)), poses, _xy(front), steer, rate, joints, reverse
    )


def _trace(
    vehicle: Vehicle,
    point: complex,
    legs: list[tuple[float, Segment]],
    angles: tuple[float, ...],
    rear: bool,
    speed: float,
    step: float,
    cancel: Callable[[], bool] | None,
    refinement: int,
    progress: Callable[[float], None] | None,
) -> list[Station]:
    units = vehicle.units
    fine_point, fine_angles = point, angles
    total = sum(abs(s.length) for _, s in legs)
    rows: list[Station] = []
    dist = 0.0
    for t, leg in legs:
        k, end = leg.curvature, leg.last
        rev = leg.length < 0
        row = _station(
            units, point, angles, t, rear, k, dist, rev, rows[-1] if rows else None, speed
        )
        if not rows or row.rate is None or rev != rows[-1].reverse:
            rows.append(row)
        # Bound circular chord sag by 1 mm and tangent increments by 0.02 rad.
        bend = max(abs(k), abs(end))
        n = refinement * ceil(abs(leg.length) * max(1 / step, sqrt(bend / 0.008), bend / 0.02))
        if (len(rows) + n) * len(units) > 30000:
            raise DrawingError("Shorten this path or split it into separate manoeuvres.")
        h = leg.length / n
        for i in range(n):
            if cancel and cancel():
                raise DrawingError("The swept path calculation was stopped.")
            low, high = k + (end - k) * i / n, k + (end - k) * (i + 1) / n
            if progress and i % 100 == 0:
                progress(dist / total)
            # Run a half-step grid from the same start, including through gear
            # changes. Check both accumulated drift and front chord sag.
            mid = (low + high) / 2
            dz, tm, am = _step(units, fine_angles, t, h / 2, low, mid, rear)
            midpoint = fine_point + dz
            dz, _, fine_angles = _step(units, am, tm, h / 2, mid, high, rear)
            fine_point = midpoint + dz
            z, t, angles = _step(units, angles, t, h, low, high, rear)
            dist += abs(h)
            point += z
            rows.append(_station(units, point, angles, t, rear, high, dist, rev, rows[-1], speed))
            front_mid = midpoint + rect(units[0].wheelbase, tm) if rear else midpoint
            chord_mid = (complex(*rows[-2].front) + complex(*rows[-1].front)) / 2
            fine = _poses(units, fine_point, fine_angles, rear)
            if abs(front_mid - chord_mid) > 0.0015 or any(
                abs(p.point - q.point) > 0.0005 for p, q in zip(fine, rows[-1].axles)
            ):
                return []
    return rows


def _corners(unit: Unit, poses: Sequence[Pose]) -> np.ndarray:
    front = unit.wheelbase + unit.front_overhang
    left = 0.5j * unit.width
    offsets = np.array(
        [front + left, front - left, front - unit.length - left, front - unit.length + left]
    )
    rear = np.array([p.point for p in poses])
    axis = np.exp(1j * np.radians([p.heading for p in poses]))
    corners = rear[:, None] + axis[:, None] * offsets
    return np.stack((corners.real, corners.imag), axis=-1)


def _slabs(unit: Unit, poses: Sequence[Pose]) -> np.ndarray:
    # Bridge consecutive footprints, including the full overhang between stations.
    corners = _corners(unit, poses)
    if len(corners) == 1:
        return sh.polygons(corners)
    return sh.convex_hull(sh.multipoints(np.concatenate((corners[:-1], corners[1:]), axis=1)))


def _line(track: np.ndarray) -> BaseGeometry:
    return sh.LineString(track) if np.any(track != track[0]) else sh.Point(track[0])


def _envelopes(
    vehicle: Vehicle, rows: list[Station], cancel: Callable[[], bool] | None
) -> tuple[BaseGeometry, BaseGeometry]:
    bodies, tyres = [], []
    for i, unit in enumerate(vehicle.units):
        poses = [r.axles[i] for r in rows]
        if len(poses) == 1:
            bodies.append(_slabs(unit, poses)[0])
        for start in range(0, len(poses) - 1, 256):
            if cancel and cancel():
                raise DrawingError("The swept path calculation was stopped.")
            bodies.append(sh.union_all(_slabs(unit, poses[start : start + 257])))
        rear = np.array([p.point for p in poses])
        axis = np.exp(1j * np.radians([p.heading for p in poses]))
        for centre in [rear] if i else [rear, rear + unit.wheelbase * axis]:
            for side in (-1, 1):
                track = centre + side * 0.5j * unit.track * axis
                line = _line(np.column_stack((track.real, track.imag)))
                tyres.append(line.buffer(unit.tyre_width / 2))
    return sh.union_all(bodies), sh.union_all(tyres)


def _measure(
    vehicle: Vehicle, rows: list[Station], body: BaseGeometry, cancel: Callable[[], bool] | None
) -> list[Station]:
    # Distance from each rear axle to the front track, with tangent continuations
    # so the initial axle separation is not counted as lateral displacement.
    front = np.array([r.front for r in rows])
    reach = sum(u.length + abs(u.hitch) for u in vehicle.units)
    ends = []
    for i, sign in ((0, -1), (-1, 1)):
        r = rows[i]
        direction = radians(r.tangent)
        if r.reference != r.front:
            direction += math.atan2(
                sin(radians(r.steering)),
                cos(radians(r.steering))
                + vehicle.units[0].track
                / 2
                / vehicle.units[0].wheelbase
                * abs(sin(radians(r.steering))),
            )
        ends.append(front[i] + _xy(rect(sign * reach * (-1 if r.reverse else 1), direction)))
    track = sh.LineString([ends[0], *front, ends[1]])
    measured = []
    for i in range(0, len(rows), 256):
        if cancel and cancel():
            raise DrawingError("The swept path calculation was stopped.")
        measured.extend(_sections(rows[i : i + 256], track, body))
    return measured


def _sections(rows: list[Station], track: sh.LineString, body: BaseGeometry) -> list[Station]:
    off = sh.distance(sh.points([[(p.x, p.y) for p in r.axles] for r in rows]), track)
    reference = np.array([r.reference for r in rows])
    angle = np.radians([r.tangent for r in rows])
    x0, y0, x1, y1 = body.bounds
    normal = np.column_stack((-np.sin(angle), np.cos(angle))) * math.hypot(x1 - x0, y1 - y0)
    cuts = sh.linestrings(np.stack((reference - normal, reference + normal), axis=1))
    parts, idx = sh.get_parts(sh.intersection(cuts, body), return_index=True)
    widths = np.zeros(len(rows))
    near = sh.distance(parts, sh.points(reference[idx])) < 1e-7
    np.maximum.at(widths, idx[near], sh.length(parts[near]))
    return [
        replace(r, offtracking=tuple(map(float, o)), width=float(w))
        for r, o, w in zip(rows, off, widths)
    ]


def _sample(
    vehicle: Vehicle,
    route: Route | Sequence[XY],
    *,
    reference: str = "front",
    reverse: bool = False,
    heading: float | None = None,
    trailers: Sequence[float] | None = None,
    speed: float = 1.0,
    step: float = 0.12,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[float], None] | None = None,
) -> list[Station]:
    if not isinstance(vehicle, Vehicle) or reference not in ("front", "rear"):
        raise DrawingError("Choose a vehicle and the front or rear axle.")
    _number(speed, 1e-6, 200, "the reference speed in m/s")
    _number(step, 1e-5, 1, "the maximum step in metres")
    if (
        not isinstance(reverse, bool)
        or (cancel is not None and not callable(cancel))
        or (progress is not None and not callable(progress))
    ):
        raise DrawingError("Choose a travel direction and a valid stop control.")
    rear = reference == "rear"
    if isinstance(route, Route):
        if reverse:
            raise DrawingError("Give a moving route with signed lengths for forward or reverse.")
        t, point = radians(route.start.heading), route.start.point
        legs = []
        for s in route.segments:
            legs.append((t, s))
            t += s.length * (s.curvature + s.last) / 2
    else:
        legs = _legs(route, reverse, rear)
        point = complex(*route[0])
    t = legs[0][0] if legs else radians(route.start.heading)
    if heading is None:
        heading = degrees(t)
    _number(heading, -1e6, 1e6, "the starting heading")
    if rear and abs(_wrap(t - radians(heading))) > 1e-9:
        raise DrawingError("Align the body with the rear axle path at the start.")
    units = vehicle.units
    if trailers is None:
        trailers = [heading] * (len(units) - 1)
    if not isinstance(trailers, (tuple, list)) or len(trailers) != len(units) - 1:
        raise DrawingError("Enter one initial heading for each trailer.")
    for angle in trailers:
        _number(angle, -1e6, 1e6, "each trailer heading")
    angles = tuple(map(radians, (heading, *trailers)))
    if not legs:  # Identical planning poses need only a stationary footprint.
        return [_station(units, point, angles, t, rear, 0, 0, False, None, speed)]
    # Refine the entire run: reverse errors can grow long after a locally accurate step.
    step = min(step, *(u.wheelbase / 10 for u in units))
    for level in range(9):
        rows = _trace(vehicle, point, legs, angles, rear, speed, step, cancel, 2**level, progress)
        if rows and all(
            abs(_wrap(radians(p.heading - q.heading))) < 0.035 and abs(p.point - q.point) < 0.25
            for r, s in zip(rows, rows[1:])
            for p, q in zip(r.axles, s.axles)
        ):
            break
    else:
        raise DrawingError("Reduce the curvature or shorten the trailer chain.")
    return rows


def drive(
    vehicle: Vehicle,
    route: Route | Sequence[XY],
    *,
    reference: str = "front",
    reverse: bool = False,
    heading: float | None = None,
    trailers: Sequence[float] | None = None,
    speed: float = 1.0,
    step: float = 0.12,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[float], None] | None = None,
) -> Sweep:
    """Follow a point line or tangent route. Speed is assumed 1 m/s at the reference.

    Give absolute initial body headings. A Route carries its own gear signs.
    At sharp front corners stop to change steering. Rear corners need tangent curves.
    """
    rows = _sample(
        vehicle,
        route,
        reference=reference,
        reverse=reverse,
        heading=heading,
        trailers=trailers,
        speed=speed,
        step=step,
        cancel=cancel,
        progress=progress,
    )
    units = vehicle.units
    body, wheels = _envelopes(vehicle, rows, cancel)
    rows = _measure(vehicle, rows, body, cancel)
    if progress:
        progress(1.0)
    over = [r.distance for r in rows if abs(r.steering) > units[0].angle + 1e-7]
    folded = [
        (r.distance, i)
        for r in rows
        for i, joint in enumerate(r.articulation, 1)
        if abs(joint) >= units[i].jackknife - 1e-8
    ]
    return Sweep(
        vehicle,
        rows,
        body,
        wheels,
        max(abs(r.steering) for r in rows),
        over,
        folded,
        speed,
        reference,
    )


def turn(
    vehicle: Vehicle,
    angle: float,
    radius: float,
    *,
    reference: str = "front",
    speed: float = 1.0,
    reverse: bool = False,
    step: float = 0.12,
) -> Sweep:
    """Circular reference track from the origin, initially east. Positive angle turns left."""
    _number(angle, -3600, 3600, "the turn angle")
    _number(radius, 0.01, 1e5, "the reference radius")
    if not isinstance(reverse, bool):
        raise DrawingError("Choose forward or reverse travel.")
    length = abs(radians(angle)) * radius * (-1 if reverse else 1)
    arc = Segment(length, math.copysign(1 / radius, angle) * (-1 if reverse else 1))
    return drive(vehicle, Route(Pose(0, 0, 0), (arc,)), reference=reference, speed=speed, step=step)


@dataclass(frozen=True)
class Contact:
    name: str
    gap: float
    shortfall: float
    on_envelope: XY
    on_obstacle: XY
    hit: bool
    overlap: BaseGeometry  # exact contact geometry, including line and point contacts
    depth: float  # deepest inset of the obstacle in the swept area, to 1 mm


@dataclass
class Clearance:
    minimum: float | None
    contacts: list[Contact]
    violations: list[Contact]
    required: float


def _obstacles(items: Obstacles) -> dict[str, BaseGeometry]:
    if not isinstance(items, (Mapping, tuple, list)) or len(items) > 10000:
        raise DrawingError("Supply up to 10,000 named obstacles or a list of shapes.")
    shapes = (
        dict(items)
        if isinstance(items, Mapping)
        else {f"Obstacle {i}": g for i, g in enumerate(items, 1)}
    )
    for name, shape in shapes.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise DrawingError("Give each obstacle a short name.")
        if (
            not isinstance(shape, BaseGeometry)
            or shape.is_empty
            or shape.has_z
            or sh.get_num_coordinates(shape) > 100000
            or not np.all(np.abs(sh.get_coordinates(shape)) <= 1e8)
            or not shape.is_valid
        ):
            raise DrawingError("Give each obstacle a valid, non-empty 2D shape.")
    return shapes


def check(envelope: BaseGeometry, obstacles: Obstacles, clearance: float = 0) -> Clearance:
    """Test contact, including touch, and any shortfall in requested free space."""
    _number(clearance, 0, 1e5, "the required clearance")
    if not isinstance(envelope, (sh.Polygon, sh.MultiPolygon)):
        raise DrawingError("Give a polygon for the swept envelope.")
    _obstacles([envelope])
    contacts = []
    for name, shape in _obstacles(obstacles).items():
        gap = envelope.distance(shape)
        hit = envelope.intersects(shape)
        overlap = envelope.intersection(shape)
        a, b = nearest_points(envelope, shape)
        depth = 0.0
        if hit:
            x, y, right, top = overlap.bounds
            # Distance to the boundary is 1-Lipschitz, so the bounding diagonal
            # plus one witness distance gives an upper bound for the deepest point.
            depth = envelope.boundary.distance(b)
            high = depth + math.hypot(right - x, top - y)
            while high - depth > 0.001:
                mid = (high + depth) / 2
                inside = envelope.buffer(-mid).intersection(overlap)
                if inside.is_empty:
                    high = mid
                else:
                    depth, b = mid, inside.representative_point()
            a = nearest_points(envelope.boundary, b)[0]
        contacts.append(
            Contact(
                name,
                gap,
                max(0, clearance - gap),
                (a.x, a.y),
                (b.x, b.y),
                hit,
                overlap,
                depth,
            )
        )
    return Clearance(
        min((c.gap for c in contacts), default=None),
        contacts,
        [c for c in contacts if c.hit or c.shortfall > 1e-9],
        clearance,
    )


# Dubins (1957) and Reeds & Shepp (1990). Solve in unit-radius coordinates.
# A word is a sequence of (signed curvature, signed distance) pairs.
_Word = tuple[tuple[int, float], ...]


def _advance(z: complex, a: float, k: float, length: float) -> tuple[complex, float]:
    if not k:
        return z + rect(length, a), a
    return z + rect(2 * sin(length * k / 2) / k, a + length * k / 2), a + length * k


def _span(first: int, last: int, middle: _Word) -> tuple[complex, float]:
    """Vector between outer circle centres when the first arc exits pointing east."""
    z, a = -1j * first, 0.0
    for k, length in middle:
        z, a = _advance(z, a, k, length)
    return z + rect(last, a + pi / 2), a


def _middles(first: int, last: int, distance: float, reverse: bool) -> Iterator[_Word]:
    # CSC, CCSC, CSCC and CCSCC. Optional interior quarter turns fix the
    # transverse component. Solve the remaining right triangle for the straight.
    quarters = (0, pi / 2, -pi / 2) if reverse else (0,)
    for before in quarters:
        for after in quarters:
            left = ((-first, before),) if before else ()
            right = ((-last, after),) if after else ()
            base, _ = _span(first, last, left + right)
            local = base * rect(1, first * before)
            square = distance**2 - local.imag**2
            if square >= -1e-10:
                long = sqrt(max(0, square))
                for x in (long, -long) if reverse else (long,):
                    yield left + ((0, x - local.real),) + right
    if first == last and distance <= 4 + 1e-10:
        # CCC: two chords of length 2 meeting at the middle circle centre.
        b = 2 * math.asin(min(1, distance / 4))
        for angle in (b, -b):
            yield ((-first, angle if reverse else angle % (2 * pi)),)
    elif first != last and reverse:
        # CCCC: equal middle arcs b,b or b,-b. The centre spacing divided
        # by two is |2-exp(i*b)| or |2*cos(b)-1| respectively.
        d = distance / 2
        for value, sign in (((5 - d * d) / 4, 1), ((1 + d) / 2, -1), ((1 - d) / 2, -1)):
            if abs(value) <= 1 + 1e-10:
                b = math.acos(max(-1, min(1, value)))
                for angle in (b, -b):
                    yield ((-first, angle), (first, sign * angle))


def _connections(start: Pose, end: Pose, radius: float, reverse: bool) -> list[Route]:
    origin = radians(start.heading)
    goal = (end.point - start.point) * rect(1 / radius, -origin)
    angle = _wrap(radians(end.heading) - origin)
    routes = []
    seen = set()

    def arc(a: float) -> float:
        if abs(_wrap(a)) < 1e-12:
            return 0.0
        return _wrap(a) if reverse else a % (2 * pi)

    for first in (1, -1):
        for last in (1, -1):
            target = goal + 1j * (rect(last, angle) - first)
            for middle in _middles(first, last, abs(target), reverse):
                base, rotation = _span(first, last, middle)
                a = phase(target) - phase(base) if abs(target) > 1e-12 else 0.0
                word = (
                    (first, arc(a * first)),
                    *middle,
                    (last, arc((angle - a - rotation) * last)),
                )
                z, t = 0j, 0.0
                clean = []
                for k, length in word:
                    if abs(length) * radius > 1e-8:
                        z, t = _advance(z, t, k, length)
                        clean.append((k, length * radius))
                key = tuple((k, round(d, 8)) for k, d in clean)
                if (
                    key in seen
                    or abs(z - goal) * radius > 1e-6
                    or abs(_wrap(t - angle)) > 1e-7
                    or any(abs(d) > 10000 for k, d in clean)
                ):
                    continue
                seen.add(key)
                routes.append(Route(start, tuple(Segment(d, k / radius) for k, d in clean)))
    return sorted(routes, key=lambda r: r.length)


def _shortest(start: Pose, end: Pose, radius: float, reverse: bool) -> Route:
    _number(radius, 0.01, 1e5, "the rear axle radius")
    if not isinstance(start, Pose) or not isinstance(end, Pose):
        raise DrawingError("Enter start and finish poses at the rear axle.")
    routes = _connections(start, end, radius, reverse)
    if not routes:
        raise DrawingError("Bring the poses closer together or reduce the turning radius.")
    return routes[0]


def dubins(start: Pose, end: Pose, radius: float) -> Route:
    """Shortest forward-only connection, measured at the rear axle."""
    return _shortest(start, end, radius, False)


def reeds_shepp(start: Pose, end: Pose, radius: float) -> Route:
    """Shortest connection allowing changes between forward and reverse."""
    return _shortest(start, end, radius, True)


@dataclass
class Plan:
    route: Route | None
    method: str
    expanded: int
    reason: str = ""

    @property
    def found(self) -> bool:
        return self.route is not None


@dataclass
class _Node:
    pose: Pose
    angles: tuple[float, ...]
    segments: tuple[Segment, ...]
    distance: float


def _move(
    node: _Node,
    legs: tuple[Segment, ...],
    units: tuple[Unit, ...],
    obstacles: BaseGeometry,
    clearance: float,
    stopped: Callable[[], bool],
) -> _Node | None:
    """Integrate one planner edge, testing swept slabs rather than just grid endpoints."""
    point, angles = node.pose.point, node.angles
    poses = [_poses(units, point, angles, True)]
    step = min(0.12, *(u.wheelbase / 10 for u in units))
    for leg in legs:
        k = leg.curvature
        count = ceil(abs(leg.length) * max(1 / step, abs(k) / 0.02, sqrt(abs(k) / 0.008)))
        if count + len(poses) > 30000 // len(units):
            return None
        h = leg.length / count
        for _ in range(count):
            if stopped():
                return None
            z, _, angles = _step(units, angles, angles[0], h, k, k, True)
            point += z
            if any(
                abs(_wrap(a - b)) >= radians(u.jackknife)
                for a, b, u in zip(angles, angles[1:], units[1:])
            ):
                return None
            poses.append(_poses(units, point, angles, True))
    if not obstacles.is_empty:
        for unit, track in zip(units, zip(*poses)):
            if sh.dwithin(obstacles, _slabs(unit, track), clearance).any():
                return None
    return _Node(
        poses[-1][0], angles, node.segments + legs, node.distance + sum(abs(s.length) for s in legs)
    )


def path(
    start: Pose,
    end: Pose,
    vehicle: Vehicle,
    obstacles: Obstacles = (),
    *,
    clearance: float = 0,
    reverse: bool = True,
    grid: float = 1.0,
    seconds: float = 2.0,
    cancel: Callable[[], bool] | None = None,
    progress: Callable[[int], None] | None = None,
) -> Plan:
    """Rear axle poses. Trailers start aligned and finish free. Replay with reference='rear'.

    Try analytic paths, then hybrid A* with continuous poses keyed by grid cell,
    body angles and gear. Grid spacing and search time are adjustable search settings.
    """
    _number(clearance, 0, 1e5, "the required clearance")
    _number(grid, 0.05, 100, "the search spacing")
    _number(seconds, 0, 120, "the search time in seconds")
    if not isinstance(start, Pose) or not isinstance(end, Pose) or not isinstance(vehicle, Vehicle):
        raise DrawingError("Enter a vehicle and two rear axle poses.")
    if (
        not isinstance(reverse, bool)
        or (cancel is not None and not callable(cancel))
        or (progress is not None and not callable(progress))
    ):
        raise DrawingError("Choose a gear option and valid search controls.")
    deadline = monotonic() + seconds
    shapes = _obstacles(obstacles)
    geometry = sh.GeometryCollection(list(shapes.values()))
    sh.prepare(geometry)
    units = vehicle.units
    radius = units[0].radius
    root = _Node(start, (radians(start.heading),) * len(units), (), 0)
    expanded = 0
    cancelled = False

    def stopped() -> bool:
        nonlocal cancelled
        cancelled = cancelled or bool(cancel and cancel())
        return cancelled or monotonic() >= deadline

    def failure(reason: str) -> Plan:
        return Plan(None, "not found", expanded, reason)

    if not stopped():
        if not _move(root, (), units, geometry, clearance, stopped):
            return failure("The starting vehicle has too little clearance.")
        if not geometry.is_empty and sh.dwithin(geometry, _slabs(units[0], [end])[0], clearance):
            return failure("The final powered unit has too little clearance.")

    def verified(route: Route) -> bool:
        # Edge trials use one grid. Replay the whole route with the same
        # accumulated-error checks and refined footprints as drive().
        if not route.segments:
            return True
        try:
            rows = _sample(vehicle, route, reference="rear", cancel=stopped)
        except DrawingError:
            return False
        if any(
            abs(j) >= u.jackknife - 1e-8
            for row in rows
            for j, u in zip(row.articulation, units[1:])
        ):
            return False
        if not geometry.is_empty:
            for i, u in enumerate(units):
                if (
                    stopped()
                    or sh.dwithin(geometry, _slabs(u, [r.axles[i] for r in rows]), clearance).any()
                ):
                    return False
        return not stopped()

    # Keep the continuous best arrival in each bin. The angular resolution follows
    # the heading change of one full-lock step.
    bins = max(8, ceil(2 * pi * radius / grid))
    queue = [(abs(end.point - start.point), 0, root)]
    costs = {}
    serial = 0
    while queue and not stopped():
        _, _, node = heapq.heappop(queue)
        expanded += 1
        if progress:
            progress(expanded)
        if node is root or expanded % 5 == 0:
            options = _connections(node.pose, end, radius, reverse)
            if reverse and node is root:
                options += _connections(node.pose, end, radius, False)
                options.sort(key=lambda r: r.length)
            for option in options[: 12 if node is root else 2]:
                if stopped():
                    break
                done = _move(node, option.segments, units, geometry, clearance, stopped)
                if done and not stopped() and verified(Route(start, done.segments)):
                    method = "Hybrid A*"
                    if node is root:
                        method = (
                            "Reeds-Shepp" if any(s.length < 0 for s in done.segments) else "Dubins"
                        )
                    return Plan(Route(start, done.segments), method, expanded)
        for gear in (1, -1) if reverse else (1,):
            for k in (0, 1 / radius, -1 / radius):
                if stopped():
                    break
                nxt = _move(node, (Segment(gear * grid, k),), units, geometry, clearance, stopped)
                if not nxt:
                    continue
                p = nxt.pose
                key = (
                    round(p.x / grid),
                    round(p.y / grid),
                    gear,
                    *(round(a * bins / (2 * pi)) % bins for a in nxt.angles),
                )
                if costs.get(key, math.inf) <= nxt.distance:
                    continue
                costs[key] = nxt.distance
                serial += 1
                lower = max(
                    abs(end.point - p.point),
                    radius * abs(_wrap(nxt.angles[0] - radians(end.heading))),
                )
                heapq.heappush(queue, (nxt.distance + lower, serial, nxt))
    return failure(
        "Search stopped."
        if cancelled
        else "Time limit reached."
        if monotonic() >= deadline
        else "Grid exhausted."
    )


def draw(
    sweep: Sweep, obstacles: Obstacles = (), clearance: float = 0, interval: float = 5
) -> Drawing:
    """Outline bodies at distance intervals. Label clearance conflicts in red."""
    _number(interval, 0.01, 1e5, "the drawing interval")
    if not isinstance(sweep, Sweep) or not sweep.stations:
        raise DrawingError("Calculate a swept path before making the drawing.")
    shapes = _obstacles(obstacles)
    report = check(sweep.body, shapes, clearance)
    rows, vehicle = sweep.stations, sweep.vehicle
    low, bottom, right, top = sh.total_bounds([sweep.body, *shapes.values()])
    pad = max(1, 0.06 * max(right - low, top - bottom))
    out = Drawing(
        (low - pad, bottom - pad, right + pad, top + pad),
        vehicle.name + " swept path",
        colors={
            "BODY": 4,
            "TYRES": 5,
            "VEHICLE": 7,
            "CONFLICT": 1,
            "REFERENCE": 3,
            "OBSTACLE": 8,
            "STATION": 7,
        },
        signs=["Traffic engineer"],
    )
    out.area(sweep.body, "BODY", "#d9eeed", "#17756f")
    out.area(sweep.wheels, "TYRES", "#789dc4")
    if len(rows) > 1:
        out.line([r.reference for r in rows], "REFERENCE", "#116862", dash=True)
    marked = []
    next_mark = 0.0
    for r in rows:
        if r.distance >= next_mark or r is rows[-1]:
            marked.append(r)
            next_mark += interval
            for unit, p in zip(vehicle.units, r.axles):
                out.line(_corners(unit, [p])[0], "VEHICLE", width=0.18, closed=True)
                half = rect(unit.track / 2, radians(p.heading) + pi / 2)
                out.line([_xy(p.point - half), _xy(p.point + half)], "VEHICLE", width=0.35)
            out.text(r.reference, f"{r.distance:.1f}", "STATION", size=2.1, halo=True)

    for c in report.contacts:
        bad = c.hit or c.shortfall > 1e-9
        layer, color = ("CONFLICT", "#ab3627") if bad else ("OBSTACLE", "#6b7786")
        for part in sh.get_parts(shapes[c.name]):
            if isinstance(part, sh.Polygon):
                out.area(part, layer, color, color, alpha=0.35)
            elif isinstance(part, sh.LineString):
                out.line(part.coords, layer, color, 0.45)
            elif isinstance(part, sh.Point):
                out.area(part.buffer(out.mm(1)), layer, color)
        if bad:
            out.line([c.on_obstacle, c.on_envelope], layer, color, 0.45)
            out.text(c.on_obstacle, c.name, layer, color=color, halo=True)
    out.check(
        not sweep.over_lock,
        f"Peak steering {sweep.peak_steering:.2f} deg",
        f"Inner wheel limit {vehicle.units[0].angle:.2f} deg"
        + (f", first exceeded at {sweep.over_lock[0]:.2f} m" if sweep.over_lock else ""),
    )
    if len(vehicle.units) > 1:
        out.check(
            not sweep.jackknife,
            "Trailer articulation",
            (
                f"Jack-knife warning at {sweep.jackknife[0][0]:.2f} m, "
                f"trailer {sweep.jackknife[0][1]}"
            )
            if sweep.jackknife
            else "Within the entered limits",
        )
    if report.minimum is not None:
        out.check(
            not report.violations,
            f"Least clearance {report.minimum:.3f} m",
            f"Required {clearance:g} m, including a check for contact",
        )
        out.table(
            "Obstacles",
            ["Name", "Gap m", "Short m", "Hit", "Depth m"],
            [
                [
                    c.name,
                    round(c.gap, 3),
                    round(c.shortfall, 3),
                    "Yes" if c.hit else "No",
                    round(c.depth, 3),
                ]
                for c in report.contacts
            ],
            digits=3,
        )
    else:
        out.check(None, "No obstacles supplied")
    out.table(
        "Path",
        None,
        [
            ["Reference", sweep.reference.capitalize() + " axle"],
            ["Travel", f"{rows[-1].distance:.2f} m"],
            ["Greatest section width", f"{max(r.width for r in rows):.3f} m"],
            ["Greatest off-tracking", f"{max(max(r.offtracking) for r in rows):.3f} m"],
            ["Reference speed", f"{sweep.speed:g} m/s"],
            ["Peak moving rate", f"{max(abs(r.rate or 0) for r in rows):.2f} deg/s"],
        ],
    )
    if len(vehicle.units) > 1:
        out.table(
            "Trailer joints",
            ["No.", "Peak deg", "Limit deg"],
            [
                [i, round(max(abs(r.articulation[i - 1]) for r in rows), 2), u.jackknife]
                for i, u in enumerate(vehicle.units[1:], 1)
            ],
            digits=2,
        )
    out.table(
        "Station readings",
        ["m", "Width m", "Offset m", "Steer deg", "deg/s"],
        [
            [
                round(r.distance, 2),
                round(r.width, 3),
                round(max(r.offtracking), 3),
                round(r.steering, 2),
                "Stop" if r.rate is None else round(r.rate, 2),
            ]
            for r in marked
        ],
        digits=3,
    )
    out.notes.extend(
        [
            vehicle.source,
            "Green shows the body sweep and blue the tyre tracks.",
            "Level ground and no slip assumed. Check mirrors, grades and headroom.",
            "A traffic engineer must check vehicle data, clearance and manoeuvres.",
        ]
    )
    if any(r.rate is None for r in rows):
        out.notes.append("Stop at steering jumps before changing the wheel angle.")
    return out
