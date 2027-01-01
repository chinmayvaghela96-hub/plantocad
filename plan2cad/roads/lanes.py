"""Lane marking for a whole road, from nothing but its kerb lines.

1. The kerbs cut the drawing into areas; every kerb has road on one side only.
2. Long kerbs are joined across openings, where the marking runs straight on.
3. Kerbs that face each other form a carriageway, which is divided into lanes.
4. Lines, cat eyes, arrows, crossings, stop lines and yellow boxes follow from that.

Everything is in metres. Traffic keeps left.
"""

import math
from dataclasses import dataclass, field
from functools import cached_property

import numpy as np
import shapely
import shapely.affinity
import shapely.geometry.polygon
from shapely.geometry import LineString, MultiLineString, MultiPoint, Point, Polygon
from shapely.ops import polygonize, substring, unary_union

from ..model import DrawingError

EDGE = 0.225  # kerb to the middle of the edge line
WIDTH = 0.15
STUD = 9.0  # spacing of cat eyes
DASH, GAP = 1.5, 3.0
LANE = 3.1  # narrowest lane
ARROWS = 45.0
OPENING = 170.0  # longest opening an edge line is carried across
BAR, BAR_STEP = 0.5, 1.0  # zebra
BOX_STEP = 2 * math.sqrt(2)  # yellow box: lines 2 m apart, at 45 degrees


@dataclass
class Run:
    """A kerb that runs along the road, driven with the road on its right."""

    pts: np.ndarray
    next: "Run | None" = None  # the kerb it carries on to, across an opening
    before: "Run | None" = None

    @property
    def line(self):
        return LineString(self.pts)


@dataclass
class Chain:
    """Kerbs joined across openings into one edge of a road."""

    line: LineString
    open: list  # (from, to) along the line, where there is no kerb


@dataclass
class Strip:
    """One carriageway. ``left`` and ``right`` are seen in the driving direction."""

    left: LineString
    right: LineString
    left_open: list
    right_open: list
    width: float
    lanes: int
    service: bool = False
    two_way: bool = False
    link: bool = False  # a short connection between two roads
    stops: list = field(default_factory=list)  # (from, to, junction) along the left edge

    @cached_property
    def area(self) -> Polygon:
        return Polygon([*self.left.coords, *reversed(self.right.coords)]).buffer(0)

    def way(self, spot) -> np.ndarray:
        """The driving direction next to ``spot``."""
        at = self.left.project(Point(spot))
        a = self.left.interpolate(max(at - 0.5, 0)).coords[0]
        b = self.left.interpolate(min(at + 0.5, self.left.length)).coords[0]
        return np.subtract(b, a) / max(math.dist(a, b), 1e-9)

    @property
    def length(self) -> float:
        return self.left.length


@dataclass
class Marking:
    solid: list = field(default_factory=list)  # edge lines
    dashed: list = field(default_factory=list)  # edge lines across openings
    lanes: list = field(default_factory=list)  # single dashes
    studs: list = field(default_factory=list)  # (point, colour)
    middle: list = field(default_factory=list)  # between the directions of a two-way road
    arrows: list = field(default_factory=list)  # (point, direction in degrees, kind)
    bars: list = field(default_factory=list)  # zebra bars as lines
    stops: list = field(default_factory=list)
    box: list = field(default_factory=list)  # yellow box
    words: list = field(default_factory=list)  # (point, direction, letter)
    humps: list = field(default_factory=list)  # painted triangles and squares on ramps
    strips: list = field(default_factory=list)
    road: object = None
    notes: list = field(default_factory=list)


# --------------------------------------------------------------------------- #
# The road surface
# --------------------------------------------------------------------------- #


def _tidy(lines: list[LineString]) -> list[LineString]:
    """Whole millimetres, and ends that nearly touch another kerb brought onto it."""
    out = []
    for line in lines:
        pts = np.round(np.array(line.coords)[:, :2], 3)
        keep = np.r_[True, np.any(np.diff(pts, axis=0) != 0, axis=1)]
        if keep.sum() > 1:
            out.append(LineString(pts[keep]))
    tree = shapely.STRtree(out)
    for n, line in enumerate(list(out)):
        if line.is_ring:
            continue
        for c in (line.coords[0], line.coords[-1]):
            spot = Point(c)
            for m in tree.query(spot.buffer(0.03)):
                far = out[m].distance(spot)
                if m != n and 0 < far < 0.03:
                    on = shapely.ops.nearest_points(out[m], spot)[0].coords[0]
                    past = [on[k] + (on[k] - c[k]) / far * 0.002 for k in (0, 1)]
                    out.append(LineString([c, past]))
                    break
    return out


def _carries_on(line: LineString, p, u) -> bool:
    """Whether ``line`` leads on from the end ``p``, rather than being the same kerb again."""
    if line.distance(Point(p)) >= 0.03:
        return False
    c = line.coords
    for a, b in ((c[0], c[1]), (c[-1], c[-2])):
        if math.dist(a[:2], p[:2]) < 0.03 and not line.is_ring:
            w = np.subtract(b[:2], a[:2])
            return bool(w @ u > -0.985 * max(np.hypot(*w), 1e-9))
    return True


def _limits(lines: list[LineString], loose: list) -> tuple[list[LineString], set]:
    """Lines along the edge of the drawing where kerbs were cut off, and the ends on them."""
    every = MultiLineString(lines)
    best = (0, None, None)
    # On a tie, close a skew road along its own end faces.
    for shape in (every.minimum_rotated_rectangle, every.envelope):
        if shape.geom_type != "Polygon" or not loose:
            continue
        ring = shape.exterior
        away = shapely.distance(ring, shapely.points(np.array(loose)))
        on = np.flatnonzero(away < 0.05)
        if len(on) > best[0]:
            best = (len(on), ring, on)
    count, ring, on = best
    if count < 2:
        return [], set()
    corners = [ring.project(Point(c)) for c in ring.coords[:-1]] + [ring.length]
    spots = sorted((ring.project(Point(loose[n])), loose[n]) for n in on)
    out = []
    for i, (at, p) in enumerate(spots):
        to, q = spots[(i + 1) % len(spots)]
        if len(spots) == 2 and i == 1:
            break
        to += ring.length if to <= at and i == len(spots) - 1 else 0
        between = [c + turn for turn in (0, ring.length) for c in corners[:-1]
                   if at + 0.05 < c + turn < to - 0.05]
        if len(between) > 1 or math.dist(p, q) < 1e-6:  # a side without any road
            continue
        out.append(LineString([p, *(ring.interpolate(c % ring.length).coords[0][:2]
                                    for c in between), q]))
    return out, set(on.tolist())


def _closers(lines: list[LineString]) -> list[LineString]:
    """Close the drawing where kerbs simply stop: at its limits and at small gaps."""
    tree = shapely.STRtree(lines)
    loose = {}
    for n, line in enumerate(lines):
        if line.is_ring:
            continue
        c = line.coords
        for p, q in ((c[0], c[1]), (c[-1], c[-2])):
            u = np.subtract(p[:2], q[:2])
            u = u / max(np.hypot(*u), 1e-9)
            if not any(m != n and _carries_on(lines[m], p, u)
                       for m in tree.query(Point(p).buffer(0.03))):
                loose[p[:2]] = u
    ways = [loose[p] for p in sorted(loose)]
    loose = sorted(loose)
    out, used = _limits(lines, loose)
    for i, p in enumerate(loose):  # small drafting gaps
        near = [(math.dist(p, q), j) for j, q in enumerate(loose) if j != i]
        if near and min(near)[0] < 0.6 and i not in used:
            j = min(near)[1]
            out.append(LineString([p, loose[j]]))
            used |= {i, j}
    spots = np.array(loose).reshape(-1, 2)
    options = []
    for i, p in enumerate(spots):  # ends side by side, where the drawing stops
        d = spots - p
        size = np.hypot(*d.T)
        for j in np.flatnonzero((size > 0.05) & (size < 60)):
            if j > i and not {i, int(j)} & used and max(
                    abs(d[j] @ ways[i]), abs(d[j] @ ways[j])) < 0.75 * size[j] and (
                        ways[i] @ ways[j] > 0.5):
                options.append((float(size[j]), i, int(j)))
    sides = set()
    for _, i, j in sorted(options):
        d = spots[j] - spots[i]
        one = (i, bool(ways[i][0] * d[1] - ways[i][1] * d[0] > 0))
        two = (j, bool(ways[j][0] * -d[1] + ways[j][1] * d[0] > 0))
        if one in sides or two in sides:
            continue
        line = LineString([spots[i], spots[j]])
        middle = substring(line, 0.05, line.length - 0.05)
        if not any(lines[m].intersects(middle) for m in tree.query(middle)):
            sides |= {one, two}
            out.append(line)
    # Whatever is still open, such as the mouth of a driveway: straight to the nearest kerb.
    done = used | {n for n, _ in sides}
    open_ = [i for i in range(len(spots)) if i not in done]
    made = []
    for i in open_:
        spot = Point(spots[i])
        ends = sorted((math.dist(spots[i], spots[j]), tuple(spots[j])) for j in open_ if j != i)
        goals = [(d, q) for d, q in ends if d < 25]
        for m in tree.query(spot.buffer(20)):
            if 0.03 < lines[m].distance(spot) < 20:
                q = shapely.ops.nearest_points(lines[m], spot)[0].coords[0][:2]
                goals.append((1.5 * math.dist(spots[i], q) + 2, q))
        for _, q in sorted(goals):
            line = LineString([spots[i], q])
            if line.length < 0.2:
                continue
            u = np.subtract(q, spots[i]) / line.length
            middle = substring(line, 0.05, line.length - 0.05)
            if u @ ways[i] < -0.5 or any(lines[m].intersects(middle) for m in tree.query(middle)):
                continue
            if not any(line.equals(o) for o in made):
                past = np.add(q, u * 0.002)  # so that the two really cross
                made.append(LineString([spots[i], q, past]))
            break
    return out + made


class _Kerbs:
    """Tells how much of a line lies on a kerb. Each line is compared with the kerbs beside it
    only: one shape of all kerbs makes this take minutes on a crowded drawing."""

    def __init__(self, kerbs) -> None:
        self.thin = shapely.buffer(np.array(list(getattr(kerbs, "geoms", [kerbs]))), 0.004,
                                   quad_segs=2)
        self.tree = shapely.STRtree(self.thin)

    def along(self, lines) -> np.ndarray:
        lines = np.asarray(lines)
        out, size = np.zeros(len(lines)), shapely.length(lines)
        line, near = self.tree.query(lines, predicate="intersects")
        order = np.argsort(line, kind="stable")
        line, near = line[order], near[order]
        first = np.flatnonzero(np.r_[True, line[1:] != line[:-1]]) if len(line) else []
        for a, b in zip(first, [*first[1:], len(line)]):
            n, zone = line[a], self.thin[near[a:b]]
            zone = zone[0] if b - a == 1 else shapely.union_all(zone)
            out[n] = size[n] if zone.covers(lines[n]) else lines[n].intersection(zone).length
        return out

    def hold(self, lines) -> np.ndarray:
        """Which lines lie on kerbs from end to end."""
        return self.along(lines) >= shapely.length(lines) * (1 - 1e-9)


def _segments(shape) -> np.ndarray:
    """Every straight piece of a line or an outline."""
    out = []
    for part in shapely.get_parts(shape):
        c = shapely.get_coordinates(part)
        out.append(shapely.linestrings(np.stack([c[:-1], c[1:]], 1)))
    return np.concatenate(out) if out else np.array([])


def road_area(lines: list[LineString], flip: bool = False):
    """The surface people drive on, and the lines that close it at the drawing's limits.

    Every kerb has road on one side only. A kerb drawn as two lines close together, or drawn
    twice, counts as one. ``flip`` takes the other side everywhere.
    """
    lines = _tidy(lines)
    closers = _closers(lines)
    kerbs = unary_union(lines)
    faces = np.array([f for f in polygonize(unary_union([kerbs, *closers])) if f.area > 0.001])
    if not len(faces):
        raise DrawingError("The kerb lines do not enclose a road. Check that the right layer "
                           "is chosen.")
    slim = 2 * shapely.area(faces) / shapely.length(faces) < 0.65  # inside a double kerb
    if slim.all():
        raise DrawingError("The kerb lines do not enclose a road. Check that the right layer "
                           "is chosen.")
    tree = shapely.STRtree(faces)
    one, two = tree.query(faces, predicate="intersects")
    pairs = one < two
    one, two = one[pairs], two[pairs]
    shared = shapely.intersection(shapely.boundary(faces[one]), shapely.boundary(faces[two]))
    size = shapely.length(shared)
    keep = size > 0.05
    one, two, shared, size = one[keep], two[keep], shared[keep], size[keep]
    on = _Kerbs(kerbs)
    kerb = on.along(shared)
    links: dict[tuple[int, int], float] = {}  # more than 0: other side of a kerb
    beside: dict[int, list] = {}
    for n, m, full, edge in zip(one.tolist(), two.tolist(), size, kerb):
        if slim[n] and slim[m]:
            continue
        if slim[n] or slim[m]:
            a, b = (n, m) if slim[n] else (m, n)
            beside.setdefault(a, []).append((b, edge))
            continue
        links[n, m] = links.get((n, m), 0.0) + (edge - (full - edge) * 1.5)
    for around in beside.values():  # through the body of a double kerb
        for i, (n, a) in enumerate(around):
            for m, b in around[i + 1:]:
                if n != m:
                    key = (min(n, m), max(n, m))
                    links[key] = links.get(key, 0.0) + min(a, b)

    # The strongest borders decide first.
    parent = list(range(len(faces)))
    side = [0] * len(faces)

    def root(n):
        turn = 0
        while parent[n] != n:
            turn ^= side[n]
            n = parent[n]
        return n, turn

    for (n, m), weight in sorted(links.items(), key=lambda v: -abs(v[1])):
        (a, x), (b, y) = root(n), root(m)
        if a != b:
            parent[a], side[a] = b, x ^ y ^ (weight > 0)
    groups: dict[int, tuple[list, list]] = {}
    for n in range(len(faces)):
        if not slim[n]:
            a, turn = root(n)
            groups.setdefault(a, ([], []))[turn].append(n)

    # Which of the two sides is road: it has the width of a road and lies inside the outer kerb.
    outside = unary_union(faces).buffer(0.02).buffer(-0.02)
    skin = unary_union([p.exterior for p in getattr(outside, "geoms", [outside])]).buffer(0.03)
    outer = on.along(shapely.intersection(shapely.boundary(faces), skin))

    def bend(joined) -> float:
        """Half turns the kerbs make around this side: land bulges, a road does not."""
        total = 0.0
        for g in getattr(joined, "geoms", [joined]):
            g = shapely.geometry.polygon.orient(g, 1.0)
            for ring in (g.exterior, *g.interiors):
                c = np.array(ring.coords)
                c = c[np.r_[True, np.hypot(*np.diff(c, axis=0).T) > 1e-6]]
                step = np.diff(c, axis=0)
                if len(step) < 3:
                    continue
                kerb = on.hold(shapely.linestrings(np.stack([c[:-1], c[1:]], 1)))
                after, also = np.roll(step, -1, 0), np.roll(kerb, -1)
                turn = np.arctan2(step[:, 0] * after[:, 1] - step[:, 1] * after[:, 0],
                                  (step * after).sum(1))
                total += float(turn[kerb & also].sum())
        return total / math.pi

    def worth(members):
        joined = unary_union(faces[members])
        parts = np.array(getattr(joined, "geoms", [joined]))
        a = shapely.area(parts)
        width = 2 * a / shapely.length(parts)
        fit = float(a[(width > 2.6) & (width < 20)].sum() / max(a.sum(), 1e-9)) if len(a) else 0
        cut = joined.boundary  # land runs along the edge of the drawing, a road only crosses it
        cut = 1 - float(on.along(_segments(cut)).sum()) / max(cut.length, 1e-9)
        return float(outer[members].sum()), fit - 1.5 * cut, bend(joined)

    chosen = []
    for sides in groups.values():
        marks = [worth(v) if v else (0.0, 0.0, 0.0) for v in sides]
        rim = max(sum(m[0] for m in marks), 0.3 * skin.area / 0.06)
        score = [m[0] / rim + 0.7 * m[1] - max(-1.5, min(1.5, 0.75 * m[2])) for m in marks]
        pick = int(score[1] > score[0])
        chosen += sides[pick ^ flip]
    if not chosen:
        raise DrawingError("No road was found between the kerb lines.")
    road = unary_union(faces[chosen])
    road = unary_union([g for g in getattr(road, "geoms", [road]) if g.area > 25])
    road = road.buffer(0.005, join_style="mitre").buffer(-0.005, join_style="mitre")
    if road.is_empty:
        raise DrawingError("No road was found between the kerb lines.")
    rim = road.boundary.buffer(0.01)
    thin = shapely.union_all(on.thin)
    kept = [c.intersection(rim).difference(thin) for c in closers]  # not along land or a kerb
    return road, [g for c in kept for g in getattr(c, "geoms", [c])
                  if g.geom_type == "LineString" and g.length > 0.05]


# --------------------------------------------------------------------------- #
# Kerbs that run along the road, and their way across openings
# --------------------------------------------------------------------------- #


def _angle(a, b) -> float:
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def _bend(a: float, b: float) -> float:
    return abs((b - a + 180) % 360 - 180)


def _turn(a: float, b: float) -> float:
    """Change of direction, left is positive."""
    return (b - a + 180) % 360 - 180


def _easy(size: list[float], way: list[float]) -> list[bool]:
    """For every corner (before step i): is it part of a slight bend between two straights?"""
    count = len(size)
    out = [False] * count
    long_ = [i for i in range(count) if size[i] >= 7]
    for a, b in zip(long_, [*long_[1:], *(i + count for i in long_[:1])]):
        steps = [i % count for i in range(a, b + 1)]
        bends = [_turn(way[i], way[j]) for i, j in zip(steps, steps[1:])]
        if sum(size[i] for i in steps[1:-1]) < 15 and sum(abs(v) for v in bends) < 9:
            for i in steps[1:]:
                out[i] = True
    return out


def _runs(road, closers) -> tuple[list[Run], list[np.ndarray]]:
    """Kerbs along the road, and the corners in between."""
    limits = unary_union(closers).buffer(0.03) if closers else Polygon()
    runs, turns = [], []
    for part in getattr(road, "geoms", [road]):
        part = shapely.geometry.polygon.orient(part, -1)  # road on the right of every ring
        for ring in (part.exterior, *part.interiors):
            pts = np.array(ring.simplify(0.004).coords)[:, :2]
            count = len(pts) - 1
            size = [math.dist(pts[i], pts[i + 1]) for i in range(count)]
            way = [_angle(pts[i], pts[i + 1]) for i in range(count)]
            edge = [limits.contains(LineString([pts[i], pts[i + 1]])) for i in range(count)]

            easy = _easy(size, way)

            def smooth(i, j, size=size, way=way, edge=edge, easy=easy):
                bend = _bend(way[i], way[j])
                return not edge[i] and not edge[j] and (easy[j] or bend < min(
                    9, 1.4 * min(size[i], size[j])))

            breaks = [i for i in range(count) if not smooth(i - 1, i)]
            if not breaks:
                runs.append(Run(np.array(pts)))
                continue
            corner = None
            groups = []
            for a, b in zip(breaks, [*breaks[1:], breaks[0] + count]):
                line = np.array([pts[i % count] for i in range(a, b + 1)])
                if edge[a % count]:
                    kind = "limit"
                elif sum(size[i % count] for i in range(a, b)) >= 7:
                    kind = "run"
                else:
                    kind = "turn"
                groups.append((kind, line))
            first = next((i for i, g in enumerate(groups) if g[0] != "turn"), 0)
            for kind, line in groups[first:] + groups[:first]:
                if kind == "turn":
                    corner = line if corner is None else np.vstack([corner, line[1:]])
                    continue
                if corner is not None:
                    turns.append(corner)
                    corner = None
                if kind == "run":
                    runs.append(Run(line))
            if corner is not None:
                turns.append(corner)
    return runs, turns


def _kinks(pts: np.ndarray) -> list[tuple[int, int]]:
    """Where a kerb leaves its line to the outside: (end of one straight, start of the next)."""
    size = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    long_ = [i for i, d in enumerate(size) if d >= 7]
    out = []
    for a, b in zip(long_, long_[1:]):
        bend = _turn(_angle(pts[a], pts[a + 1]), _angle(pts[b], pts[b + 1]))
        if 2 < bend < 14 and sum(size[a + 1:b]) < 12:
            out.append((a + 1, b))
    return out


def _join(runs: list[Run], road) -> list[Run]:
    """Carry edges straight on over openings and widenings to the next kerb in line."""
    wide = road.buffer(0.4)
    shapely.prepare(wide)
    ends, starts = [], []  # (run, index of the point, place, direction)
    for n, run in enumerate(runs):
        pts = run.pts
        ends.append((n, len(pts) - 1, pts[-1], _angle(pts[-2], pts[-1])))
        starts.append((n, 0, pts[0], _angle(pts[0], pts[1])))
        for a, b in _kinks(pts):
            ends.append((n, a, pts[a], _angle(pts[a - 1], pts[a])))
            starts.append((n, b, pts[b], _angle(pts[b], pts[b + 1])))
    spots = np.array([v[2] for v in starts])
    ways = np.array([v[3] for v in starts])
    options = []
    for i, (_, _, p, way) in enumerate(ends):
        u = np.array([math.cos(math.radians(way)), math.sin(math.radians(way))])
        d = spots - p
        along, over = d @ u, d @ np.array([-u[1], u[0]])
        for j in np.flatnonzero((along > 0.3) & (along < OPENING) & (
                (np.abs(over) < 0.4 + 0.006 * along) | (along < 25) & (np.abs(over) < 2.2))):
            slight = 4 if along[j] > 25 or starts[j][1] else 9
            if _bend(way, ways[j]) < slight and wide.contains(LineString([p, spots[j]])):
                options.append((float(along[j] + 20 * max(abs(over[j]) - 0.4, 0)), i, int(j)))
    taken_e, taken_s, links = set(), set(), []
    for _, i, j in sorted(options):
        if i not in taken_e and j not in taken_s:
            taken_e.add(i)
            taken_s.add(j)
            links.append((ends[i][:2], starts[j][:2]))
    # Cut the kerbs where an edge leaves or joins them half-way.
    cuts: dict[int, set] = {}
    for (n, a), (m, b) in links:
        cuts.setdefault(n, set()).add(a)
        cuts.setdefault(m, set()).add(b)
    out, begin, finish = [], {}, {}
    for n, run in enumerate(runs):
        at = sorted({0, len(run.pts) - 1} | cuts.get(n, set()))
        last = None
        for a, b in zip(at, at[1:]):
            piece = Run(run.pts[a:b + 1])
            begin[n, a], finish[n, b] = piece, piece
            out.append(piece)
            if last is not None and (n, a) not in {v[0] for v in links} and (
                    n, a) not in {v[1] for v in links}:
                last.next, piece.before = piece, last
            last = piece
    for e, s in links:
        one, two = finish.get(e), begin.get(s)
        if one is not None and two is not None and one is not two:
            one.next, two.before = two, one
    return out


def _through(run: Run, road) -> bool:
    """Whether another road crosses right through the opening after this kerb."""
    a, b = run.pts[-1], run.next.pts[0]
    size = math.dist(a, b)
    if size < 12:
        return False
    u = (b - a) / size
    side = np.array([u[1], -u[0]])  # towards the road the kerb belongs to
    hits = 0
    for t in (0.35, 0.5, 0.65):
        p = a + (b - a) * t
        ray = LineString([p - side * 45, p + side * 90]).intersection(road)
        for part in getattr(ray, "geoms", [ray]):
            if part.distance(Point(p)) < 0.1:
                before = LineString([p - side * 45, p]).intersection(part).length
                after = LineString([p, p + side * 90]).intersection(part).length
                hits += before > 14 and after > 55
    return hits >= 1


def _chains(runs: list[Run]) -> list[Chain]:
    out, seen = [], set()
    for run in sorted(runs, key=lambda r: r.before is not None):
        if id(run) in seen:
            continue
        pts, gaps, now = [], [], run
        while now is not None and id(now) not in seen:
            seen.add(id(now))
            fresh = [tuple(p) for p in now.pts]
            if pts and math.dist(pts[-1], fresh[0]) < 0.01:
                fresh = fresh[1:]
            elif pts:
                start = LineString(pts).length
                gaps.append((start, start + math.dist(pts[-1], fresh[0])))
            pts += fresh
            now = now.next
        out.append(Chain(LineString(pts), gaps))
    return out


# --------------------------------------------------------------------------- #
# Carriageways
# --------------------------------------------------------------------------- #


def _pairs(chains: list[Chain], road) -> list[Strip]:
    """Edges facing each other. Every chain has its road on the right-hand side."""
    lines = np.array([c.line for c in chains])
    tree = shapely.STRtree(lines)
    found = []
    for n, chain in enumerate(chains):
        size = chain.line.length
        count = max(2, int(size))
        along = np.minimum(size * np.arange(count + 1) / count, size - 1e-6)
        at, fore, back = (shapely.get_coordinates(shapely.line_interpolate_point(chain.line, v))
                          for v in (along, np.minimum(along + 0.05, size),
                                    np.maximum(along - 0.05, 0)))
        ways = fore - back
        ways /= np.maximum(np.hypot(*ways.T), 1e-9)[:, None]
        out = np.column_stack([ways[:, 1], -ways[:, 0]])
        rays = shapely.linestrings(np.stack([at + out * 0.05, at + out * 26], axis=1))
        hits: dict[int, tuple] = {}
        i, m = tree.query(rays, predicate="intersects")
        i, m = i[m != n], m[m != n]
        if len(i):
            far = shapely.distance(shapely.points(at[i]), shapely.intersection(rays[i], lines[m]))
            for a, b, d in zip(i, m, far):
                if a not in hits or d < hits[a][0]:
                    hits[a] = (float(d), int(b))
        here = None
        for i, s in enumerate(along):
            best = None
            if i in hits:
                far, m = hits[i]
                other = lines[m]
                t = other.project(Point(at[i] + out[i] * far))
                a = other.interpolate(max(t - 0.05, 0)).coords[0]
                b = other.interpolate(min(t + 0.05, other.length)).coords[0]
                v = np.subtract(b, a) / max(math.dist(a, b), 1e-9)
                best = (far, m, t, float(ways[i] @ v))
            good = best and best[3] < -0.9 and best[0] > 2.4 and n < best[1]
            if good and here and here["m"] == best[1] and abs(here["w"][-1] - best[0]) < 0.8:
                here["s"].append(s)
                here["t"].append(best[2])
                here["w"].append(best[0])
                here["lost"] = 0
                continue
            if here and not good and here["lost"] < 4:
                here["lost"] += 1
                continue
            if here:
                found.append(here)
            here = {"n": n, "m": best[1], "s": [s], "t": [best[2]], "w": [best[0]],
                    "lost": 0} if good else None
        if here:
            found.append(here)
    strips = []
    for f in found:
        long_ = f["s"][-1] - f["s"][0]
        width = float(np.median(f["w"]))
        if long_ < 5 or width > 24:
            continue
        one, two = chains[f["n"]], chains[f["m"]]
        t0, t1 = min(f["t"]), max(f["t"])
        a = substring(one.line, f["s"][0], f["s"][-1])
        b = substring(two.line, t0, t1)
        if a.length < 4 or b.length < 4:
            continue
        # Seen along chain ``n`` its road is on the right, so it is a left edge that way.
        strips.append(Strip(a, b.reverse(), _shift(one.open, f["s"][0], f["s"][-1]),
                            [(t1 - y, t1 - x) for x, y in _shift(two.open, t0, t1, 0)][::-1],
                            width, max(1, int(width / LANE + 1e-6))))
    return strips


def _lengthen(strips: list[Strip], road) -> None:
    """Carry a carriageway on where only one of its kerbs turns away, as before a junction."""
    shapely.prepare(road)
    areas = shapely.STRtree([s.area for s in strips])
    for s in strips:
        if s.link or s.length < 12:
            continue
        for end in (-1, 0):
            p, q = np.array(s.left.coords[end]), np.array(s.right.coords[end])
            edge = s.left if s.left.length > 6 else s.right
            back = edge.interpolate(6 if end == 0 else edge.length - 6).coords[0]
            u = np.subtract(edge.coords[end], back)
            u /= max(np.hypot(*u), 1e-9)
            across = (q - p) / max(math.dist(p, q), 1e-9)
            if abs(u @ across) > 0.35:
                continue
            far = 0.0
            for step in range(1, 26):
                a, b = p + u * step, q + u * step
                line = LineString([a + across * 0.6, b - across * 0.6])
                if not road.contains(line):
                    break
                kerb = [road.boundary.distance(Point(c)) < 1.2 for c in (a, b)]
                if not any(kerb):
                    break
                if any(strips[i] is not s and strips[i].area.intersection(
                        line.buffer(0.3)).area > 0.1 for i in areas.query(line)):
                    break
                far = float(step)
            if far < 2:
                continue
            s.__dict__.pop("area", None)
            a, b = tuple(p + u * far), tuple(q + u * far)
            if end:
                s.left = LineString([*s.left.coords, a])
                s.right = LineString([*s.right.coords, b])
            else:
                s.left = LineString([a, *s.left.coords])
                s.right = LineString([b, *s.right.coords])
                s.left_open = [(x + far, y + far) for x, y in s.left_open]
                s.right_open = [(x + far, y + far) for x, y in s.right_open]


def _shift(gaps, lo, hi, base=None):
    """The gaps that lie between ``lo`` and ``hi``, counted from ``lo`` (or from ``base``)."""
    base = lo if base is None else base
    return [(max(a, lo) - base, min(b, hi) - base) for a, b in gaps if b > lo + 0.2
            and a < hi - 0.2]


def _flip(s: Strip) -> None:
    s.__dict__.pop("area", None)
    n, m = s.left.length, s.right.length
    s.left, s.right, s.left_open, s.right_open = (
        s.right.reverse(), s.left.reverse(),
        [(m - b, m - a) for a, b in s.right_open][::-1],
        [(n - b, n - a) for a, b in s.left_open][::-1])


def _heading(line: LineString, spot) -> np.ndarray:
    at = line.project(spot)
    a = line.interpolate(max(at - 0.5, 0)).coords[0]
    b = line.interpolate(min(at + 0.5, line.length)).coords[0]
    return np.subtract(b[:2], a[:2]) / max(math.dist(a[:2], b[:2]), 1e-9)


def _across(strips: list[Strip], s: Strip, middle, u) -> list[tuple[float, float, Strip]]:
    """The carriageways that make up one road with ``s``: (from, to, strip) along ``u``."""
    ray = LineString([middle - u * 80, middle + u * 80])
    cuts = []
    for o in strips:
        spots = []
        for edge in (o.left, o.right):
            hit = ray.intersection(edge)
            for g in getattr(hit, "geoms", [hit]) if not hit.is_empty else ():
                if abs(_heading(edge, Point(g.coords[0])) @ u) < 0.3:
                    spots.append(float((np.array(g.coords[0]) - middle) @ u))
        if len(spots) == 2:
            cuts.append((min(spots), max(spots), o))
    cuts.sort(key=lambda c: c[:2])
    at = next((i for i, c in enumerate(cuts) if c[2] is s), None)
    if at is None:
        return [(-s.width / 2, s.width / 2, s)]
    first = last = at
    while first and cuts[first][0] - cuts[first - 1][1] < 15:
        first -= 1
    while last + 1 < len(cuts) and cuts[last + 1][0] - cuts[last][1] < 15:
        last += 1
    return cuts[first:last + 1]


def _side(s: Strip, longs, centres, share: float) -> tuple[float, bool]:
    """At one place along ``s``: how far to the right the middle of the road is, and whether
    it is the middle of this very carriageway, which then carries both directions."""
    p = np.array(s.left.interpolate(share, normalized=True).coords[0])
    r = np.array(s.right.interpolate(s.right.project(Point(p))).coords[0])
    u = (r - p) / max(math.dist(r, p), 1e-9)
    middle = (p + r) / 2
    ray = LineString([middle - u * 80, middle + u * 80])
    best = None
    for line in centres:
        hit = ray.intersection(line)
        if hit.is_empty:
            continue
        spot = shapely.ops.nearest_points(hit, Point(middle))[0]
        if abs(_heading(line, spot) @ u) > 0.3:
            continue
        far = float((np.array(spot.coords[0]) - middle) @ u)
        if best is None or abs(far) < abs(best):
            best = far
    if best is not None:
        return best, bool(abs(best) < 0.2 * s.width)
    # No centre line drawn: where both directions get about the same width.
    cuts = _across(longs, s, middle, u)
    size = [b - a for a, b, _ in cuts]
    choices = []
    for i, (a, b, o) in enumerate(cuts):
        uneven = abs(sum(size[:i]) - sum(size[i + 1:])) / sum(size)
        choices.append((uneven + (0.35 if len(cuts) > 1 else 0), (a + b) / 2, o is s))
        if i + 1 < len(cuts):
            uneven = abs(sum(size[:i + 1]) - sum(size[i + 1:])) / sum(size)
            choices.append((uneven, (b + cuts[i + 1][0]) / 2, False))
    _, far, both = min(choices, key=lambda c: c[0])
    return far, both


def _directions(strips: list[Strip], centres: list[LineString], ways=()) -> None:
    """Keep left: the middle of the whole road is on the driver's right.

    ``ways`` are corrections by hand: (x, y, "two-way", "one-way" or "reverse").
    """
    longs = [s for s in strips if not s.link]
    for s in longs:
        votes = [_side(s, longs, centres, v) for v in (0.5, 0.15, 0.3, 0.7, 0.85)]
        single = [far for far, both in votes if not both]
        s.two_way = len(single) < 3 and not (single and s.lanes < 2)
        flip = not s.two_way and sum(far < 0 for far in single) > len(single) / 2
        if flip:
            _flip(s)
    for s in sorted(longs, key=lambda s: -s.length):  # a short piece goes with its road
        if s.two_way and s.length < 60:
            road = next((o for o in longs if not o.two_way and _in_line(s, o)
                         and abs(o.width - s.width) < 0.35 * o.width), None)
            if road is not None:
                s.two_way = False
                middle = s.left.interpolate(0.5, normalized=True).coords[0]
                if s.way(middle) @ road.way(middle) < 0:
                    _flip(s)
    for x, y, way in ways:
        spot = Point(x, y)
        for s in longs:
            if s.area.distance(spot) < 0.5:
                if way == "reverse":
                    _flip(s)
                s.two_way = way == "two-way"


def _halves(strips: list[Strip]) -> tuple[list[Strip], list[tuple[LineString, int]]]:
    """A two-way road as two one-way halves, and the line between them."""
    out, middles = [], []
    for s in strips:
        if not s.two_way or s.link:
            out.append(s)
            continue
        steps = max(2, int(s.length / 2))
        points = []
        for i in range(steps + 1):
            p = s.left.interpolate(i / steps, normalized=True)
            q = s.right.interpolate(s.right.project(p))
            points.append(((p.x + q.x) / 2, (p.y + q.y) / 2))
        centre = LineString(points).simplify(0.01)
        count = max(1, int(s.width / 2 / LANE + 0.12))
        if s.width >= 5.5:
            middles.append((centre, count))
        m = s.right.length
        out.append(Strip(s.left, centre, s.left_open, [], s.width / 2, count, two_way=True))
        out.append(Strip(s.right.reverse(), centre.reverse(),
                         [(m - b, m - a) for a, b in s.right_open][::-1], [], s.width / 2, count,
                         two_way=True))
    return out, middles


def _service(strips: list[Strip]) -> None:
    """The outer road, where another carriageway runs the same way nearer the middle."""
    longs = [s for s in strips if not s.link]
    for s in longs:
        hits = tries = 0
        for t in np.linspace(0.1, 0.9, 9):
            p = np.array(s.left.interpolate(t, normalized=True).coords[0])
            r = np.array(s.right.interpolate(s.right.project(Point(p))).coords[0])
            u = (r - p) / max(math.dist(r, p), 1e-9)
            ray = LineString([r + u * 1.0, r + u * 40])
            tries += 1
            first = min(((ray.project(shapely.ops.nearest_points(o.left, Point(r))[0]), o)
                         for o in longs if o is not s and ray.intersects(o.left)),
                        key=lambda v: v[0], default=None)
            if first:
                o = first[1]
                gap = Point(r).distance(ray.intersection(o.left))
                hits += o.way(r) @ s.way(p) > 0 and o.lanes > s.lanes and gap > 4
        s.service = s.lanes <= 2 and hits >= 0.4 * tries


# --------------------------------------------------------------------------- #
# Drawing it
# --------------------------------------------------------------------------- #


def _inside(line: LineString, by: float) -> LineString:
    """The line moved ``by`` to the right, corner for corner."""
    pts = np.array(line.coords)[:, :2]
    step = np.diff(pts, axis=0)
    size = np.hypot(*step.T)
    pts = pts[np.r_[True, size > 1e-6]]
    if len(pts) < 2:
        return line
    step = step[size > 1e-6] / size[size > 1e-6][:, None]
    out = np.column_stack([step[:, 1], -step[:, 0]])
    first, last = np.vstack([out[:1], out]), np.vstack([out, out[-1:]])
    share = np.maximum(1 + np.sum(first * last, axis=1), 0.3)
    return LineString(pts + by * (first + last) / share[:, None])


def _cut_out(line, holes):
    rest = line.difference(holes) if holes is not None else line
    return [g for g in getattr(rest, "geoms", [rest])
            if g.geom_type == "LineString" and g.length > 0.3]


@dataclass
class Crossing:
    zone: Polygon
    along: np.ndarray  # the driving direction
    side: np.ndarray  # along the drawn lines, to the left
    deep: float
    wide: float
    raised: bool
    strip: Strip | None  # none for a connection too short to be a road

    @property
    def link(self) -> bool:
        return self.strip is None or self.strip.link and self.strip.width < 8


def _crossings(others: list[LineString], road, strips) -> list[Crossing]:
    """Pairs of drawn lines from kerb to kerb across a carriageway."""
    kerb = road.boundary
    across = []
    pieces = []
    for line in others:
        c = line.coords
        if len(c) == 2:
            pieces.append(line)
        elif len(c) <= 7 and (line.is_ring or c[0] == c[-1]):  # drawn as a box
            pieces += [LineString(v) for v in zip(c, c[1:]) if v[0] != v[1]]
    for line in pieces:
        if not 3 < line.length < 90:
            continue
        on = line.intersection(road.buffer(0.02))
        for g in getattr(on, "geoms", [on]):
            if g.geom_type == "LineString" and 3 < g.length < 30 and all(
                    kerb.distance(Point(c)) < 0.35 for c in g.coords):
                across.append(g)
    tree = shapely.STRtree(across) if across else None
    pairs = []
    for i, one in enumerate(across):
        for j in tree.query(one.buffer(14)):
            two = across[j]
            if j <= i or min(_bend(_angle(*one.coords), _angle(*two.coords)),
                             180 - _bend(_angle(*one.coords), _angle(*two.coords))) > 4:
                continue
            a, b = (np.array(g.interpolate(0.5, normalized=True).coords[0]) for g in (one, two))
            v = np.subtract(one.coords[1], one.coords[0]) / one.length
            size = math.dist(a, b)
            gap = abs(float(np.cross(np.append(v, 0), np.append(b - a, 0))[2]))
            if 2 < gap < 14 and gap > 0.62 * size and (
                    min(one.length, two.length) > 0.7 * max(one.length, two.length)):
                pairs.append((MultiLineString([one, two]).convex_hull, one, two))
    # Raised crossings are drawn with their ramps: the inner pair is the zebra.
    pairs.sort(key=lambda p: p[0].area)
    out: list[Crossing] = []
    areas = [(s, s.area) for s in strips]
    for zone, one, two in pairs:
        if any(zone.intersection(k.zone).area > 0.3 * k.zone.area for k in out):
            continue
        if zone.intersection(road).area < 0.8 * zone.area:
            continue
        v = np.subtract(one.coords[1], one.coords[0]) / one.length
        ends = [np.array(g.interpolate(0.5, normalized=True).coords[0]) for g in (one, two)]
        deep = math.dist(*ends)
        u = (ends[1] - ends[0]) / deep  # along the kerbs, also where the crossing is askew
        centre = zone.centroid

        def fits(s, u=u, centre=centre):
            return abs(s.way(centre) @ u) > 0.8

        home = max((p for p in areas if fits(p[0])), key=lambda p: p[1].intersection(zone).area,
                   default=None)
        if home is None or home[1].intersection(zone).area < 0.3 * zone.area:
            home = min((p for p in areas if fits(p[0])), key=lambda p: p[1].distance(zone),
                       default=None)
        if home is None or home[1].distance(zone) > 40:
            near = sorted((s for s in strips if not s.link and s.length > 30),
                          key=lambda s: min(s.left.distance(zone), s.right.distance(zone)))[:2]
            if not near or min(near[0].left.distance(zone), near[0].right.distance(zone)) > 15:
                continue
            lean = sum(float(s.way(centre) @ u) for s in near)
            home = (None, None)
        else:
            lean = float(home[0].way(centre) @ u)
        if lean < 0:
            u = -u
        if u[0] * v[1] - u[1] * v[0] < 0:
            v = -v
        both = [(s, s.area.intersection(zone)) for s in strips if s.two_way and fits(s)]
        both = [(s, a) for s, a in both if a.area > 0.25 * zone.area]
        raised = any(0.3 < g.distance(zone) < 1.7 and min(
            _bend(_angle(*g.coords), _angle(*one.coords)),
            180 - _bend(_angle(*g.coords), _angle(*one.coords))) < 4 and g.buffer(
                2, cap_style="flat").intersects(zone) for g in across)
        wide = (one.length + two.length) / 2
        if len(both) == 2:  # each direction gets its own stop line
            for s, part in both:
                sign = 1 if s.way(centre) @ u > 0 else -1
                out.append(Crossing(part, sign * u, sign * v, deep, wide / 2, raised, s))
            continue
        out.append(Crossing(zone, u, v, deep, wide, raised, home[0]))
    return out


def _in_line(s: Strip, o: Strip) -> bool:
    """Whether the longer ``o`` carries on where the short ``s`` ends."""
    if o is s or o.length < max(25, 1.5 * s.length):
        return False
    p = np.add(s.left.interpolate(0.5, normalized=True).coords[0],
               s.right.interpolate(0.5, normalized=True).coords[0]) / 2
    ends = [(np.add(o.left.coords[i], o.right.coords[i]) / 2, i) for i in (0, -1)]
    q, i = min(ends, key=lambda e: math.dist(e[0], p))
    far = math.dist(p, q)
    if far > 60:
        return False
    u = o.way(o.left.coords[i])
    v = s.way(p)
    return abs(u @ v) > 0.97 and abs((p - q) @ np.array([-u[1], u[0]])) < 3 + 0.06 * far


def _links(strips: list[Strip], closers) -> None:
    """Short connections between two roads get no lines of their own."""
    limit = unary_union(closers).buffer(3) if closers else Polygon()
    for s in strips:
        if s.length >= 45 or s.left_open or s.right_open or s.left.intersects(limit):
            continue
        if s.width >= 8:
            s.link = s.length < 1.5 * s.width and not any(_in_line(s, o) for o in strips)
            continue
        middle = s.left.interpolate(0.5, normalized=True)
        near = [o for o in strips if o.length > max(60, s.length) and min(
            o.left.distance(middle), o.right.distance(middle)) < 45]
        s.link = bool(near) and all(abs(o.way(middle) @ s.way(middle)) < math.cos(
            math.radians(12)) for o in near)


def _link_ways(strips: list[Strip]) -> None:
    """Traffic in a connection leaves one road and joins the next, going the same way."""
    longs = [s for s in strips if not s.link and s.length > 30]
    for s in strips:
        if not s.link or not longs:
            continue
        middle = s.left.interpolate(0.5, normalized=True)
        near = sorted(longs, key=lambda o: min(o.left.distance(middle),
                                               o.right.distance(middle)))[:2]
        lean = sum(float(o.way(middle) @ s.way(middle)) for o in near)
        if lean < 0:
            _flip(s)


def _bays(chains: list[Chain], others: list[LineString]) -> None:
    """Bus bays drawn next to a kerb open that kerb."""
    for line in others:
        if len(line.coords) < 3 or line.is_ring or not 15 < line.length < 120:
            continue
        a, b = Point(line.coords[0]), Point(line.coords[-1])
        for c in chains:
            if c.line.distance(a) < 0.2 and c.line.distance(b) < 0.2:
                x, y = sorted((c.line.project(a), c.line.project(b)))
                if y - x > 0.75 * line.length and line.hausdorff_distance(
                        substring(c.line, x, y)) < 6:
                    if not any(p < y and q > x for p, q in c.open):
                        c.open = sorted([*c.open, (x, y)])
                    break


def mark(kerbs: list[LineString], centres=(), others=(), arrows: float = ARROWS,
         flip: bool = False, ways=(), surface=None, crossings=()) -> Marking:
    """All markings for the road between ``kerbs``.

    ``surface``: the road and the lines that cut it off, when the drawing itself shows them.
    ``crossings``: lines from a layer for pedestrian crossings; then no others are looked for.
    """
    if not isinstance(arrows, (float, int)) or not math.isfinite(arrows) or arrows <= 0:
        raise DrawingError("Give a positive distance in metres between arrows.")
    kerbs = [k for k in kerbs if k.length > 0]
    if not kerbs:
        raise DrawingError("There are no kerb lines to work from.")
    road, closers = surface or road_area(kerbs, flip)
    runs, turns = _runs(road, closers)
    runs = _join(runs, road)
    crossed = [r for r in runs if r.next is not None and _through(r, road)]
    for r in crossed:
        r.next.before = None
        r.next = None
    chains = _chains(runs)
    _bays(chains, others)
    strips = _pairs(chains, road)
    _links(strips, closers)
    if not any(not s.link for s in strips):
        raise DrawingError("No carriageway was found between the kerb lines.")
    _lengthen(strips, road)
    _directions(strips, list(centres), ways)
    strips, middles = _halves(strips)
    _service(strips)
    _link_ways(strips)
    out = Marking(strips=strips, road=road)
    zebras = _crossings(list(crossings or others), road, strips)
    boxes = _boxes(out, crossed, road, zebras, strips)
    clear = unary_union([z.zone.buffer(0.3) for z in zebras] + [b.buffer(0.4) for b in boxes])
    _edges(out, chains, turns, strips, closers, clear, [z.zone for z in zebras if z.link])
    for s in strips:
        if not s.link:
            _strip(out, s, strips, zebras, boxes, clear, arrows)
    for line, count in middles:
        ends = unary_union([clear, *(z.zone.buffer(3) for z in zebras)])
        if count > 1:  # two solid lines where each side has more than one lane
            for by in (-WIDTH, WIDTH):
                out.middle += _cut_out(_inside(line, by), ends)
            continue
        at = 1.5
        while at + 3 <= line.length:
            out.middle += _cut_out(substring(line, at, at + 3), ends)
            at += 7.5
    for z in zebras:
        _zebra(out, z, boxes)
    return out


def _edges(out: Marking, chains, turns, strips, closers, clear, short) -> None:
    """Lines just inside every kerb, carried across openings as short dashes."""
    links = [s for s in strips if s.link and s.width < 8]
    quiet = [e for s in links for e in (s.left, s.right)]
    skip = [e.buffer(EDGE + 0.1, cap_style="flat") for e in quiet]
    if quiet:
        both = unary_union(quiet).buffer(0.02)

        def belongs(line):
            """Whether a kerb is there for a connection, and not for the road it leaves."""
            size = line.length
            return size < 60 and line.distance(both) < 0.01 and (
                size < 25 or line.intersection(both).length > 0.35 * size)

        own = [c.line for c in chains if belongs(c.line)]
        near = unary_union([*quiet, *own])
        for pts in turns:  # the corners of a connection, up to the road it joins
            if near.distance(Point(pts[0])) < 0.05 or near.distance(Point(pts[-1])) < 0.05:
                skip.append(LineString(pts).buffer(EDGE + 0.1, cap_style="flat"))
        for c in chains:  # the rest of its own kerbs
            if belongs(c.line):
                skip.append(c.line.buffer(EDGE + 0.1, cap_style="flat"))
    for zone in short:
        for line in [LineString(t) for t in turns] + [c.line for c in chains]:
            if line.length < 40 and line.distance(zone) < 0.5:
                skip.append(line.buffer(EDGE + 0.1, cap_style="flat"))
    if closers:
        skip.append(unary_union(closers).buffer(EDGE + 0.05))
    bays = []
    for c in chains:
        for a, b in c.open:
            if b - a > 1 and c.line.interpolate((a + b) / 2).distance(out.road.boundary) < 0.02:
                bays.append(substring(c.line, a, b).buffer(EDGE + 0.1, cap_style="flat"))
    holes = unary_union([*skip, *bays, clear])
    inner = out.road.buffer(-EDGE, join_style="mitre")
    for part in getattr(inner, "geoms", [inner]):
        for ring in (part.exterior, *part.interiors):
            rest = ring.difference(holes)
            if rest.geom_type == "MultiLineString":
                rest = shapely.ops.linemerge(rest)
            out.solid += [g for g in getattr(rest, "geoms", [rest]) if g.length > 0.6]

    colours = [s for s in strips if not s.link]
    side_tree = shapely.STRtree([e for s in colours for e in (s.left, s.right)])
    areas = [(s, s.area) for s in strips if not s.link]
    for c in chains:
        if quiet and belongs(c.line):
            continue
        for a, b in c.open:
            gap = substring(c.line, a, b)
            if gap.length > 1 and not _mouth(gap, areas):
                out.dashed += _cut_out(_inside(gap, EDGE), clear)
        line = _inside(c.line, EDGE)
        k = line.length / max(c.line.length, 1e-9)
        at = 0.5 * (c.line.length % STUD)
        while at < c.line.length:
            hole = next(((a, b) for a, b in c.open if a <= at <= b), None)
            p = line.interpolate(at * k)
            if not clear.contains(p) and not (hole and _mouth(substring(c.line, *hole), areas)):
                near_ = colours[int(side_tree.nearest(p)) // 2]
                left = near_.left.distance(p) < near_.right.distance(p)
                out.studs.append((p.coords[0], "green" if hole else
                                  "yellow" if left and not near_.service else "red"))
            at += STUD


def _mouth(gap: LineString, areas) -> bool:
    """Whether a side road with both directions comes in through this opening."""
    zone = gap.buffer(18, single_sided=True, cap_style="flat").buffer(0)
    u = np.subtract(gap.coords[-1], gap.coords[0]) / max(gap.length, 1e-9)
    middle = gap.interpolate(0.5, normalized=True)
    ways = [float(np.cross(np.append(u, 0), np.append(s.way(middle), 0))[2]) for s, a in areas
            if a.intersects(zone) and abs(s.way(middle) @ u) < 0.5]
    return any(w > 0.5 for w in ways) and any(w < -0.5 for w in ways)


def _strip(out: Marking, s: Strip, strips, zebras, boxes, clear_zone, arrows: float) -> None:
    left, right = _inside(s.left, EDGE), _inside(s.right, -EDGE)
    size = left.length
    for z in zebras:
        if z.zone.intersection(s.area).area > 0.3 * z.zone.area and abs(
                z.along @ s.way(z.zone.centroid)) > 0.8:
            spots = [left.project(Point(c)) for c in z.zone.exterior.coords]
            s.stops.append((min(spots), max(spots), any(
                b.distance(z.zone) < 2.5 and (np.subtract(b.centroid.coords[0],
                                                          z.zone.centroid.coords[0]) @ z.along) > 0
                for b in boxes)))
    s.stops.sort()
    clear = [(a - 7.0, b + 5.0) for a, b, _ in s.stops]

    def middle(at: float, share: float):
        p = np.array(left.interpolate(at).coords[0])
        q = np.array(left.interpolate(min(at + 0.1, size)).coords[0])
        o = np.array(left.interpolate(max(at - 0.1, 0)).coords[0])
        u = (q - o) / max(math.dist(q, o), 1e-9)
        ray = LineString([p, p + np.array([u[1], -u[0]]) * (s.width + 6)])
        hit = ray.intersection(right)
        r = np.array(shapely.ops.nearest_points(hit, Point(p))[0].coords[0]) if not hit.is_empty \
            else np.array(right.interpolate(right.project(Point(p))).coords[0])
        if math.dist(p, r) < s.lanes * LANE - 0.75 and s.lanes > 1:
            return None, u
        return p + (r - p) * share, u

    for n in range(1, s.lanes):
        at, count = 1.0, 0
        while at + DASH <= size:
            if not any(a < at + DASH and at < b for a, b in clear):
                a, b = middle(at, n / s.lanes)[0], middle(at + DASH, n / s.lanes)[0]
                line = LineString([a, b]) if a is not None and b is not None else None
                if line is not None and not line.intersects(clear_zone):
                    out.lanes.append(line)
                    stud = at + DASH + GAP / 2
                    if count % 2 == 0 and stud < size and not any(a < stud < b for a, b in clear):
                        p = middle(stud, n / s.lanes)[0]
                        if p is not None and not clear_zone.contains(Point(p)):
                            out.studs.append((tuple(p), "white"))
            count += 1
            at += DASH + GAP

    # Arrows in every lane: before junctions, shortly before each way out, and in between.
    exits = _exits(s, strips)
    ends = _dead_end(s, strips, out.road)
    fixed = {}
    for a, _, junction in s.stops:
        if a > 16:
            fixed[a - (19 if junction else 14)] = ("junction" if junction else "")
    if ends:
        last = s.stops[-1][0] if s.stops and s.stops[-1][1] > size - 30 else size
        if last > 22:
            fixed = {k: v for k, v in fixed.items() if k < last - 25}
            fixed[last - 18] = ends
    for a, side in exits:
        spot = a - 16
        if spot > 1 and all(abs(spot - f) > 12 for f in fixed):
            fixed[spot] = side
    count = max(1, round(size / arrows))
    for i in range(count):
        spot = size * (i + 0.5) / count
        if all(abs(spot - f) > 0.5 * arrows for f in fixed):
            fixed[spot] = ""
    for at, sort in sorted(fixed.items()):
        if sort == "both":  # no single compulsory turn can be inferred
            continue
        if at < 0 or at + 5 > size or any(a - 1 < at + 5 and at < b for a, b, _ in s.stops):
            continue
        for n in range(s.lanes):
            p, u = middle(at, (n + 0.5) / s.lanes)
            if p is None or clear_zone.contains(Point(p)):
                continue
            kind = "straight"
            if sort in ("left-only", "right-only"):
                kind = sort
            elif sort == "junction" and s.lanes == 1:
                kind = "left-only" if s.service else "straight"
            elif n == 0 and sort in ("left", "junction"):
                kind = "straight-left"
            elif n == s.lanes - 1 and (sort == "right" or sort == "junction" and not s.service):
                kind = "straight-right"
            out.arrows.append((tuple(p), math.degrees(math.atan2(u[1], u[0])), kind))
    for a, _, junction in s.stops:
        if junction and not s.service and s.lanes > 1 and a > 12:
            for n, letter in enumerate("STOP"):
                p, u = middle(a - 6.0, (n + 1) / 5)
                if p is None:
                    continue
                out.words.append((tuple(p), math.degrees(math.atan2(u[1], u[0])), letter))


def _exits(s: Strip, strips) -> list[tuple[float, str]]:
    """Where a connection leaves this road, and on which side."""
    out = []
    for edge, gaps, side in ((s.left, s.left_open, "left"), (s.right, s.right_open, "right")):
        for a, b in gaps:
            gap = substring(edge, a, b)
            for o in strips:
                if o is s or o.length > 60 and not o.link:
                    continue
                start, end = Point(o.left.coords[0]), Point(o.left.coords[-1])
                if min(start.distance(gap), end.distance(gap)) < 14 and start.distance(
                        gap) < end.distance(gap) - 1 and abs(
                            o.way(start) @ s.way(start)) < math.cos(math.radians(12)):
                    out.append((a, side))
                    break
    return sorted(out)


def _dead_end(s: Strip, strips, road) -> str:
    """At a T the only way on is the way the other road runs."""
    end = np.array(s.left.coords[-1])
    other = np.array(s.right.coords[-1])
    u = s.way(end)
    middle = (end + other) / 2
    ray = LineString([middle, middle + u * 45])
    on = ray.intersection(road)
    first = min(getattr(on, "geoms", [on]), key=lambda g: g.distance(Point(middle)))
    if first.is_empty or first.length > 42 or first.distance(Point(middle)) > 0.5:
        return ""
    turns = set()
    for o in strips:
        if o is s or o.link or not first.intersects(o.area):
            continue
        cross = float(u[0] * o.way(middle)[1] - u[1] * o.way(middle)[0])
        if abs(cross) > 0.8:
            turns.add("left-only" if cross > 0 else "right-only")
    return "both" if len(turns) > 1 else next(iter(turns), "")


def _zebra(out: Marking, z: Crossing, boxes) -> None:
    middle = np.array(z.zone.centroid.coords[0])
    u, v = z.along, z.side
    count = max(1, int(z.wide - 0.45))
    for i in range(count):
        side = (i - (count - 1) / 2) * BAR_STEP
        out.bars.append(LineString([middle + v * side - u * z.deep / 2,
                                    middle + v * side + u * z.deep / 2]))
    studs = int(z.wide / 0.5)
    row = [(i - (studs - 1) / 2) * 0.5 for i in range(studs)]
    for end in (-1, 1):
        out.studs += [(tuple(middle + v * side + u * end * z.deep / 2), "yellow") for side in row]
    if z.link:  # a connection: only cat eyes warn the driver
        at = middle - u * (z.deep / 2 + 1.6)
        out.studs += [(tuple(at + v * side), "red") for side in row[::2]]
        return
    half = z.wide / 2 - EDGE
    behind = any(b.distance(z.zone) < 2.5 and np.subtract(
        b.centroid.coords[0], z.zone.centroid.coords[0]) @ u < 0 for b in boxes)
    start = z.strip.left.project(z.zone.centroid) < 6 or z.strip.left.distance(
        z.zone) > 0.5 and np.subtract(z.strip.left.coords[0], middle) @ u > 0
    leave = middle + u * (z.deep / 2 + (1.1 if z.raised else 0.3))
    if not any(b.distance(Point(leave)) < 1.5 for b in boxes):
        out.stops.append(LineString([leave - v * half, leave + v * half]))
    if not z.raised and (behind or start):  # traffic is leaving the junction here
        return
    stop = middle - u * (z.deep / 2 + (2.4 if z.raised else 1.5))
    out.stops.append(LineString([stop - v * half, stop + v * half]))
    out.studs += [(tuple(stop + u * 0.2 + v * side), "red") for side in row]
    if z.raised:
        out.studs += [(tuple(stop + u * 0.85 + v * side), "red") for side in row[::2]]
        for side in row[::2]:  # triangles up the ramp, squares down the other side
            tip = middle - u * (z.deep / 2 + 0.15) + v * side
            back = tip - u * 0.9
            out.humps.append(Polygon([tip, back + v * 0.3, back - v * 0.3]))
        for i, side in enumerate(row):
            for j in range(2):
                if (i + j) % 2 == 0:
                    a = middle + u * (z.deep / 2 + 0.1 + 0.45 * j) + v * (side - 0.25)
                    out.humps.append(Polygon([a, a + u * 0.45, a + u * 0.45 + v * 0.5,
                                              a + v * 0.5]))


def _boxes(out: Marking, crossed: list[Run], road, zebras, strips) -> list[Polygon]:
    """Yellow box where two roads cross right through each other."""
    ends = [Point(r.pts[-1]) for r in crossed]
    todo = list(range(len(ends)))
    boxes = []
    while todo:
        group = [todo.pop(0)]
        for n in list(todo):
            if any(ends[n].distance(ends[g]) < 75 for g in group):
                group.append(n)
                todo.remove(n)
        zone = MultiPoint([ends[g] for g in group]).convex_hull
        inner = zone.buffer(12, join_style="mitre").intersection(road)
        beyond = [_outward(z.zone, zone) for z in zebras if z.zone.distance(zone) < 25]
        if beyond:  # the box lies between the crossings
            inner = inner.difference(unary_union(beyond))
        inner = max(getattr(inner, "geoms", [inner]), key=lambda g: g.area)
        inner = inner.buffer(-EDGE, join_style="mitre")
        if inner.is_empty or inner.area < 60:
            continue
        inner = max(getattr(inner, "geoms", [inner]), key=lambda g: g.area)
        boxes.append(inner)
        if not any(s.lanes > 1 and s.area.distance(inner) < 5 for s in strips):
            continue  # small streets: keep it clear, but paint no box
        x0, y0, x1, y1 = inner.bounds
        x, y, reach = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0 + y1 - y0
        out.box.append(LineString(inner.exterior.coords))
        half = int(reach / 2 / BOX_STEP) + 1
        for d in (i * BOX_STEP for i in range(-half, half + 1)):
            for way in (1, -1):
                line = LineString([(x + d - reach, y - way * reach),
                                   (x + d + reach, y + way * reach)])
                out.box += _cut_out(line.intersection(inner), None)
    return boxes


def _outward(zebra: Polygon, zone: Polygon):
    """The crossing and everything behind it, seen from the junction."""
    a, b = np.array(zone.centroid.coords[0]), np.array(zebra.centroid.coords[0])
    box = np.array(zebra.minimum_rotated_rectangle.exterior.coords)[:3]
    sides = [(q - p) / max(math.dist(p, q), 1e-9) for p, q in zip(box, box[1:])]
    u = max(sides + [-v for v in sides], key=lambda v: float(v @ (b - a)))
    return unary_union([shapely.affinity.translate(zebra, *(u * d)) for d in range(0, 40, 2)]
                       ).buffer(0.025, join_style="mitre")
