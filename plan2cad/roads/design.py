"""Exact geometry of a junction: kerbs, lanes, stop lines and islands, in metres.

One shape is used by the drawing, the simulation and the page, so they cannot disagree.
Traffic keeps left. On an arm, "in" is the half driven towards the junction; seen looking
outwards from the junction it is the right-hand half.
"""

import bisect
import math
from dataclasses import dataclass, field

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from ..model import DrawingError, Pt

ZEBRA = 3.0  # width of a pedestrian crossing
SETBACK = 1.0  # clear space on both sides of the crossing
RING_WIDTH = 4.0  # one lane around the island
EXTRA_LENGTH = 60.0  # full-width part of an added lane near the junction
TAPER = 30.0  # length over which it opens
YELLOW, ALL_RED = 3, 2  # seconds after every green


@dataclass
class ArmPlan:
    """One arm as designed. ``extra``: lanes added near the stop line."""

    name: str
    side: str
    path: list[Pt]
    lanes_in: int
    lanes_out: int
    lane_width: float
    median: float
    footpath: float
    extra: int = 0
    free_left: bool = False
    kind: str = "residential"
    stop: float = 0.0  # distance of the stop line along the arm
    line: "Axis" = None
    mouth: float = 0.0  # where the straight kerbs begin

    def outer_in(self, d: float) -> float:
        """Distance from the centre line to the kerb of the incoming half."""
        return self.median / 2 + self.lane_width * (self.lanes_in + self.extra * self.opening(d))

    def outer_out(self, d: float) -> float:
        return self.median / 2 + self.lane_width * self.lanes_out

    def opening(self, d: float) -> float:
        """How far an added lane has opened: 1 near the junction, 0 beyond the taper."""
        return min(1.0, max(0.0, (self.stop + EXTRA_LENGTH + TAPER - d) / TAPER))


class Axis:
    """Centre line of an arm, extended straight into the junction and away from it."""

    def __init__(self, path: list[Pt], beyond: float = 400.0) -> None:
        if len(path) < 2 or any(len(p) != 2 or any(
                not isinstance(v, (int, float)) or not math.isfinite(v) for v in p) for p in path):
            raise DrawingError("Give at least two points with numeric coordinates for each arm.")
        points = _smooth(path)
        # Where the first stretch comes closest to the middle of the junction.
        (x0, y0), (x1, y1) = points[0], points[min(3, len(points) - 1)]
        size = math.dist((x0, y0), (x1, y1))
        if not size or not math.isfinite(size):
            raise DrawingError("Give distinct points along the arm, starting near the junction.")
        ux, uy = (x1 - x0) / size, (y1 - y0) / size
        back = x0 * ux + y0 * uy
        if back:
            points.insert(0, (x0 - ux * back, y0 - uy * back))
        (xa, ya), (xb, yb) = points[-2], points[-1]
        size = math.dist((xa, ya), (xb, yb))
        self.drawn = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
        points.append((xb + (xb - xa) / size * beyond, yb + (yb - ya) / size * beyond))
        self.points = points
        self.at = [0.0]
        for a, b in zip(points, points[1:]):
            self.at.append(self.at[-1] + math.dist(a, b))

    def point(self, d: float, offset: float = 0.0) -> Pt:
        """Point at a distance along the arm; a positive offset is left looking outwards."""
        i = min(max(bisect.bisect_right(self.at, d) - 1, 0), len(self.points) - 2)
        (xa, ya), (xb, yb) = self.points[i], self.points[i + 1]
        size = self.at[i + 1] - self.at[i]
        ux, uy = (xb - xa) / size, (yb - ya) / size
        t = d - self.at[i]
        if offset:
            nx, ny = self.normal(d)
            return xa + ux * t + nx * offset, ya + uy * t + ny * offset
        return xa + ux * t, ya + uy * t

    def direction(self, d: float) -> Pt:
        """Smoothly turning direction, so parallel kerbs have no steps at the bends."""
        a, b = self.point(min(d, max(d - 4, 0))), self.point(d + 4)
        size = math.dist(a, b)
        return (b[0] - a[0]) / size, (b[1] - a[1]) / size

    def normal(self, d: float) -> Pt:
        ux, uy = self.direction(d)
        return -uy, ux

    def straight(self, d: float):
        """Places on a square grid laid at one distance, for crossings on a bending road."""
        (x, y), (ux, uy) = self.point(d), self.direction(d)
        return lambda along, offset: (x + ux * (along - d) - uy * offset,
                                      y + uy * (along - d) + ux * offset)

    def stations(self, start: float, end: float, extra=()) -> list[float]:
        """Distances worth a vertex: bends, both ends and any given places."""
        inside = [
            v for a in self.at[1:-1] for v in (a - 4, a, a + 4) if start < v < end
        ]
        return sorted({start, end, *inside, *(e for e in extra if start < e < end)})

    def along(self, p: Pt) -> float:
        return LineString(self.points).project(Point(p))


def _smooth(path: list[Pt]) -> list[Pt]:
    """Take the digitising wobble out of a road, but not its bends."""
    line = LineString(path).simplify(0.4)
    return [(float(x), float(y)) for x, y in line.coords]


@dataclass
class Layout:
    arms: list[ArmPlan]
    control: str
    corner: float
    island: float  # radius of the central island
    ring_lanes: int
    own_right: bool = False  # right turns have their own green, so they need their own lane
    road: BaseGeometry = None  # everything a vehicle may drive on, islands not removed
    medians: list[Polygon] = field(default_factory=list)
    footpaths: BaseGeometry = None
    warnings: list[str] = field(default_factory=list)
    eased: float = 0.0  # how far from the middle a wide road is still narrowing

    @property
    def ring(self) -> float:
        """Outer radius of the roundabout."""
        return self.island + RING_WIDTH * self.ring_lanes


def _strip(arm: ArmPlan, start: float, end: float, pad: float = 0.0) -> Polygon:
    marks = arm.line.stations(start, end, (
        arm.stop + EXTRA_LENGTH, arm.stop + EXTRA_LENGTH + TAPER))
    left = [arm.line.point(d, arm.outer_out(d) + pad) for d in marks]
    right = [arm.line.point(d, -arm.outer_in(d) - pad) for d in marks]
    return Polygon(left + right[::-1]).buffer(0)


def layout(arms: list[dict], option: dict) -> Layout:
    """Lay out one option. ``option["arms"]`` holds the changes per arm, in the same order."""
    changes = option.get("arms") or [{}] * len(arms)
    if len(arms) < 2 or len(changes) != len(arms):
        raise DrawingError("Give at least two arms and one set of changes per arm.")
    plans = []
    for arm, change in zip(arms, changes):
        merged = {**arm, **{k: v for k, v in change.items() if v is not None}}
        plan = ArmPlan(
            name=merged["name"], side=merged["side"], path=[tuple(p) for p in merged["path"]],
            lanes_in=merged["lanes_in"], lanes_out=merged["lanes_out"],
            lane_width=merged["lane_width"], median=merged["median"],
            footpath=merged["footpath"], extra=merged.get("extra", 0),
            free_left=merged.get("free_left", False), kind=merged.get("kind", "residential"),
        )
        if plan.lanes_in == 0:
            plan.extra, plan.free_left = 0, False
        plan.line = Axis(plan.path)
        plans.append(plan)
    result = Layout(plans, option["control"], option.get("corner", 9.0),
                    option.get("island", 8.0), option.get("ring_lanes", 2),
                    option["control"] == "signal" and option.get("phases") == "opposite")

    # Stop lines depend on the corners and the corners on the widths at the stop line, so
    # settle them in turns.
    for _ in range(4):
        before = [arm.stop for arm in plans]
        _shape(result)
        if all(abs(a - arm.stop) < 0.01 for a, arm in zip(before, plans)):
            break
    for arm in plans:
        if arm.stop > arm.line.drawn - 40:
            raise DrawingError(
                f"{arm.name} meets the next road at too sharp an angle for this layout.")
    _finish(result)
    return result


def _shape(plan: Layout) -> None:
    strips = [_strip(arm, 0, arm.line.drawn) for arm in plan.arms]
    tapers = _tapers(plan, strips)
    plan.eased = max((math.hypot(*p) for t in tapers for p in _points(t)), default=0.0)
    middle = shapely.union_all([*strips, *tapers])
    if plan.control == "roundabout":
        middle = shapely.union_all([middle, Point(0, 0).buffer(plan.ring, quad_segs=64)])
    # Rolling a circle of the corner radius along the inside of the kerbs rounds every corner
    # with exactly that radius.
    r = plan.corner
    road = middle.buffer(r, quad_segs=48, join_style="mitre").buffer(-r, quad_segs=48)
    ends = shapely.union_all([
        _strip(arm, arm.line.drawn - 1, arm.line.drawn + 3 * r, 0.02) for arm in plan.arms
    ])
    # Where a wide road meets a narrow one, its square end would stick out as a sharp ear.
    road = shapely.union_all([road.difference(ends), *strips])
    if isinstance(road, Polygon):
        road = Polygon(road.exterior)  # small leftover holes between arms are paved
    plan.road = road
    # Shrinking and growing removes the hair-thin leftovers that run along straight kerbs.
    rounded = road.difference(middle).buffer(-1e-4).buffer(1e-4)
    # A junction corner touches two roads; a rounded bend of one road is not a corner.
    around = [*strips]
    if plan.control == "roundabout":
        around.append(Point(0, 0).buffer(plan.ring, quad_segs=64))
    corners = [
        piece for piece in getattr(rounded, "geoms", [rounded])
        if sum(piece.distance(s) < 0.05 for s in around) > 1
    ]
    for i, arm in enumerate(plan.arms):
        own = _strip(arm, 0, arm.line.drawn, 0.05)
        others = shapely.union_all([s for j, s in enumerate(strips) if j != i])
        near = [*_points(others.intersection(own))]
        # The rounded corners that touch this arm.
        for piece in corners:
            if piece.distance(strips[i]) < 0.05:
                near += _points(piece.intersection(own.buffer(0.1)))
        if plan.control == "roundabout":
            near += _points(Point(0, 0).buffer(plan.ring).intersection(own))
        reach = max((arm.line.along(p) for p in near if arm.line.along(p) < 120), default=8.0)
        arm.mouth = reach
        arm.stop = reach + 2 * SETBACK + ZEBRA


def _tapers(plan: Layout, strips: list[Polygon]) -> list[Polygon]:
    """Where a wide road runs into a narrower one, its square end is eased into the kerb."""
    out = []
    for i, arm in enumerate(plan.arms):
        for edge in (arm.outer_out(0), -arm.outer_in(0)):
            corner = arm.line.point(0, edge)
            gaps = [(strip.distance(Point(corner)), j) for j, strip in enumerate(strips) if j != i]
            step = min(gaps)[0]
            if step < 0.1:
                continue
            # The next road round on that side.
            x, y = corner
            beside = []
            for _, j in gaps:
                other = plan.arms[j]
                d = max(other.line.along(corner), 0) + 3 * step
                side = [other.outer_out(d), -other.outer_in(d)]
                end = min((other.line.point(d, o) for o in side),
                          key=lambda p: math.hypot(p[0] - x, p[1] - y))
                if d < 60:
                    beside.append((math.hypot(end[0] - x, end[1] - y), end, other.line.point(d)))
            if beside:
                _, end, axis = min(beside)
                out.append(Polygon([(0, 0), corner, end, axis]).buffer(0))
    return out


def _points(shape: BaseGeometry) -> list[Pt]:
    return [tuple(p) for p in shapely.get_coordinates(shape).tolist()]


def _finish(plan: Layout) -> None:
    for arm in plan.arms:
        if arm.median >= 0.3:
            nose = arm.stop  # people cross in front of it on level road
            marks = arm.line.stations(nose, arm.line.drawn)
            half = arm.median / 2
            plan.medians.append(Polygon(
                [arm.line.point(d, half) for d in marks]
                + [arm.line.point(d, -half) for d in reversed(marks)]))
    walks = []
    for arm in plan.arms:
        if arm.footpath:
            walks.append(_strip(arm, 0, arm.line.drawn, arm.footpath))
    width = min((a.footpath for a in plan.arms if a.footpath), default=0)
    if width:
        corners = plan.road.buffer(width, quad_segs=48).intersection(
            Point(0, 0).buffer(max(plan.eased, *(a.stop for a in plan.arms)) + 2))
        beyond = [
            _strip(a, a.line.drawn, a.line.drawn + 30, 20) for a in plan.arms
        ]
        plan.footpaths = shapely.union_all([*walks, corners]).difference(
            shapely.union_all([plan.road, *beyond]))
    else:
        plan.footpaths = Polygon()


def conflicts(plan: Layout, buildings: list[list[Pt]]) -> list[dict]:
    """Buildings on the map that the road or its footpath would run into."""
    needed = shapely.union_all([plan.road, plan.footpaths])
    out = []
    for shape in buildings:
        if len(shape) < 3:
            continue
        house = shapely.make_valid(Polygon(shape))
        area = house.intersection(needed).area
        if area > 1.0:
            out.append({"area": round(area, 1), "outline": shape})
    return out


# --------------------------------------------------------------------------- #
# Lines for the page and the drawing
# --------------------------------------------------------------------------- #


def rings(shape: BaseGeometry) -> list[list[Pt]]:
    parts = [
        p for p in getattr(shape, "geoms", [shape]) if isinstance(p, Polygon) and p.area > 0.05
    ]
    return [
        [tuple(p) for p in ring.coords]
        for part in parts for ring in (part.exterior, *part.interiors)
    ]


def markings(plan: Layout) -> dict[str, list]:
    """Painted lines: lane lines, stop or give-way lines and zebra bars."""
    lanes, stops, zebra, arrows = [], [], [], []
    for arm in plan.arms:
        line, w, half = arm.line, arm.lane_width, arm.median / 2
        far = line.drawn
        for n in range(1, arm.lanes_in):
            lanes.append([line.point(d, -half - n * w) for d in line.stations(arm.stop, far)])
        for n in range(arm.extra):  # added lanes begin where they are fully open
            side = half + (arm.lanes_in + n) * w
            lanes.append([line.point(d, -side) for d in line.stations(
                arm.stop, min(far, arm.stop + EXTRA_LENGTH))])
        for n in range(1, arm.lanes_out):
            lanes.append([line.point(d, half + n * w) for d in line.stations(arm.stop, far)])
        if arm.median < 0.3 and arm.lanes_in and arm.lanes_out:
            lanes.append([line.point(d) for d in line.stations(arm.stop, far)])
        near = arm.mouth + SETBACK
        at = line.straight(near + ZEBRA / 2)
        if arm.lanes_in:
            stops.append([at(arm.stop, -half), at(arm.stop, -arm.outer_in(arm.stop))])
        left, right = arm.outer_out(near), -arm.outer_in(near)
        n = int((left - right) // 1.0)
        for i in range(n):  # half-metre bars with half-metre gaps
            o = right + ((left - right) - n) / 2 + i + 0.25
            if abs(o + 0.25) < half + 0.3 and half >= 0.15:
                continue
            zebra.append([at(near, o), at(near, o + 0.5),
                          at(near + ZEBRA, o + 0.5), at(near + ZEBRA, o)])
        number = plan.arms.index(arm)
        for n, turns in enumerate(lane_turns(plan, number)):
            o = -(half + (arm.lanes_in + arm.extra - n - 0.5) * w)
            arrows.append({"at": line.point(arm.stop + 8, o), "turns": sorted(turns), "arm": number,
                           "way": [-v for v in line.direction(arm.stop + 8)]})
    return {"lanes": lanes, "stops": stops, "zebra": zebra, "arrows": arrows}


def turn(plan_arms: list, start: int, end: int) -> str:
    """Name of the movement from one arm to another when keeping left."""
    a = plan_arms[start].line.direction(plan_arms[start].stop + 5)
    b = plan_arms[end].line.direction(plan_arms[end].stop + 5)
    # Angle between driving in and driving out: positive turns left.
    change = math.degrees(math.atan2(-a[0] * b[1] + a[1] * b[0], -a[0] * b[0] - a[1] * b[1]))
    if abs(change) <= 40:
        return "straight"
    return "left" if change > 0 else "right"


def movements(plan: Layout) -> dict[int, list[tuple[int, str]]]:
    """For every incoming arm, where one can go, from the leftmost to the rightmost turn."""
    count = len(plan.arms)
    out = {}
    for i, arm in enumerate(plan.arms):
        if not arm.lanes_in:
            continue
        # Arms are stored clockwise, so the next one is the leftmost turn.
        order = [(i + step) % count for step in range(1, count)]
        out[i] = [(j, turn(plan.arms, i, j)) for j in order if plan.arms[j].lanes_out]
    return out


def lane_turns(plan: Layout, index: int) -> list[set[str]]:
    """Turns allowed from each lane, from the kerb lane to the lane at the median."""
    arm = plan.arms[index]
    total = arm.lanes_in + arm.extra
    kinds = [kind for _, kind in movements(plan).get(index, [])]
    if not total or not kinds:
        return []
    lanes: list[set[str]] = [set() for _ in range(total)]
    has = {k: k in kinds for k in ("left", "straight", "right")}
    first = 1 if arm.free_left and total > 1 and has["left"] else 0
    if has["left"]:
        lanes[0].add("left")
    rest = range(first, total)
    if has["straight"]:
        # The lane at the median is kept for right turns when there are lanes to spare.
        spare = has["right"] and len(rest) >= (2 if plan.own_right else 3)
        for n in rest:
            if not (spare and n == total - 1):
                lanes[n].add("straight")
        if has["right"]:
            lanes[-1].add("right")
    else:
        for n in rest:
            if has["right"] and (not has["left"] or n >= total / 2 or n == total - 1):
                lanes[n].add("right")
            elif has["left"]:
                lanes[n].add("left")
    return [turns or {"straight"} for turns in lanes]
