"""The walls and openings of a floor plan as elements that can be changed.

A plan that was read is one shape of all walls. Here it is taken apart into straight walls, the
openings in them and blocks (columns and what is not straight). Put together again the elements
give the same shape, so a plan nobody has changed stays as it was drawn. All in metres, from the
``origin`` of the plan, which is in units of the drawing.
"""

import math
import re
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, mapping, shape

from .. import cad_export as cad
from .. import safe
from ..model import DrawingError, Items

GRID = 0.0005
EVEN = 0.012  # faces of one wall on both sides of an opening may be this far out of line
LEAST = 0.004  # m2; a smaller rest is the corner of a joint and belongs to its wall
SWINGS = ("a+", "a-", "b+", "b-")
LETTERS = {"wall": "W", "door": "D", "window": "N", "block": "C", "way": "P"}


@dataclass(frozen=True)
class Element:
    id: str
    kind: str  # "wall", "door", "window", "block" or "way": an open passage between two walls
    shape: Polygon
    a: tuple[float, float] = (0.0, 0.0)  # both ends of the middle line
    b: tuple[float, float] = (0.0, 0.0)
    thick: float = 0.0
    host: str = ""  # the wall an opening stands in
    sure: float = 1.0
    why: str = ""  # what is doubtful about it
    state: str = "read"  # "read", "changed", "added" or "confirmed"
    locked: bool = False
    swing: str = ""  # of a door: hinge at end a or b, opening to side + or - of the wall

    @property
    def long(self) -> float:
        return math.dist(self.a, self.b)

    @property
    def way(self) -> np.ndarray:
        return (np.array(self.b) - self.a) / max(self.long, 1e-9)

    def to_dict(self) -> dict:
        # These values also go into undo and redo. Round only displayed measurements.
        out = {"id": self.id, "kind": self.kind, "a": list(self.a), "b": list(self.b),
               "thick": self.thick, "sure": self.sure, "state": self.state,
               "shape": _rings(self.shape)}
        for name in ("host", "why", "locked", "swing"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        return out


def _rings(ring: Polygon) -> list:
    return [[[float(v) for v in p] for p in part] for part in mapping(ring)["coordinates"]]


def element(data: dict) -> Element:
    ring = shape({"type": "Polygon", "coordinates": data["shape"]})
    known = re.fullmatch(r"[WDNCP]\d{1,7}", str(data["id"])) and data["kind"] in LETTERS
    if not known or not ring.is_valid or ring.is_empty or not isinstance(
            data.get("locked", False), bool) or not all(
                isinstance(data[k], (tuple, list)) for k in "ab"):
        raise ValueError("bad element")
    a, b = (tuple(float(v) for v in data[n]) for n in "ab")
    numbers = [*a, *b, float(data["thick"]), *shapely.get_coordinates(ring).ravel()]
    if len(a) != 2 or len(b) != 2 or not all(map(math.isfinite, numbers)):
        raise ValueError("bad element")
    sure = float(data.get("sure", 1))
    if not 0 <= sure <= 1 or data["kind"] != "block" and (
            float(data["thick"]) <= 0 or math.dist(a, b) <= 0.01):
        raise ValueError("bad element")
    return Element(str(data["id"]), data["kind"], ring, a, b, float(data["thick"]),
                   str(data.get("host", ""))[:12], sure,
                   str(data.get("why", ""))[:200], str(data.get("state", "read"))[:12],
                   bool(data.get("locked")),
                   data["swing"] if data.get("swing") in SWINGS else "")


def bar(a, b, thick: float) -> Polygon:
    """The rectangle of a wall from the ends of its middle line."""
    a, b = np.array(a, float), np.array(b, float)
    d = (b - a) / max(float(np.hypot(*(b - a))), 1e-9)
    n = np.array([-d[1], d[0]]) * thick / 2
    return Polygon([a - n, b - n, b + n, a + n])


@dataclass
class Model:
    """Everything that stands on one floor. ``elements`` are never changed, only exchanged."""

    elements: dict[str, Element]
    origin: tuple[float, float]
    per: float  # units of the drawing in one metre
    box: list[float] | None = None
    warnings: list[str] = field(default_factory=list)
    count: int = 0  # the highest number given so far; numbers are never used again
    shut: object = field(default=None, compare=False, repr=False)  # kept to find rooms quickly

    def fresh(self, kind: str) -> str:
        self.count += 1
        return f"{LETTERS[kind]}{self.count}"

    def copy(self) -> "Model":
        return replace(self, elements=dict(self.elements), warnings=list(self.warnings))

    def of(self, *kinds: str) -> list[Element]:
        return [e for e in self.elements.values() if e.kind in kinds]

    def inside(self, wall: str) -> list[Element]:
        return [e for e in self.elements.values() if e.host == wall]

    def filled(self):
        return safe.union_all([e.shape for e in self.elements.values() if e.kind != "way"], GRID)

    def to_plan(self, p) -> tuple[float, float]:
        return (p[0] - self.origin[0]) / self.per, (p[1] - self.origin[1]) / self.per

    def to_drawing(self, p) -> tuple[float, float]:
        return p[0] * self.per + self.origin[0], p[1] * self.per + self.origin[1]

    def layout(self) -> cad.Layout:
        """What the rest of the program takes for a plan that was read."""
        openings = [cad.Opening(e.kind, e.shape, e.long) for e in self.of("door", "window")]
        whole = cad._tidy(self.filled())
        solid = safe.difference(whole, safe.union_all([o.footprint for o in openings], GRID),
                                GRID) if openings else whole
        walls = self.of("wall")
        inside: dict[str, list[Element]] = {}
        for e in self.of("door", "window"):
            inside.setdefault(e.host, []).append(e)
        runs = [run for e in walls for run in _runs(e, inside.get(e.id, []))]
        ways = []
        for e in self.of("way"):
            run = _runs(e, [])[0]
            ways.append(cad._Gap(run, run.start, run.end))
        return cad.Layout(solid, whole, runs, ways, openings,
                          self.origin, 1 / self.per, "mm", False, [], list(self.warnings))

    def to_dict(self) -> dict:
        return {"elements": [e.to_dict() for e in self.elements.values()], "per": self.per,
                "origin": list(self.origin), "box": self.box, "count": self.count,
                "warnings": self.warnings}


def check_links(m: Model) -> None:
    """New numbers must not replace existing elements, and hosts must be walls."""
    if not 0 <= m.count <= 9_999_999 or any(int(i[1:]) > m.count for i in m.elements):
        raise ValueError("bad element count")
    if any(e.host and (e.host not in m.elements or m.elements[e.host].kind != "wall")
           for e in m.elements.values()):
        raise ValueError("bad host")


def model(data: dict) -> Model:
    """From the page or a project file; raises ValueError or KeyError when it is not sound."""
    found = sorted((element(e) for e in data["elements"]), key=lambda e: int(e.id[1:]))
    out = Model({e.id: e for e in found}, (float(data["origin"][0]), float(data["origin"][1])),
                float(data["per"]), [float(v) for v in data["box"]] if data.get("box") else None,
                [str(w)[:300] for w in data.get("warnings", [])][:50], int(data["count"]))
    if len(out.elements) != len(found) or not found or not 0 < out.per < 1e9 or not all(
            map(math.isfinite, (*out.origin, *(out.box or [])))):
        raise ValueError("bad model")
    check_links(out)
    return out


def passages(walls: list[Element], whole) -> list[cad._Gap]:
    """Free ways from the end of a wall to the next wall ahead, as the reader finds them.

    A wall here goes on through the wall it meets, so its end is free only if nothing crosses it.
    """
    tree = shapely.STRtree([w.shape for w in walls]) if walls else None
    loose = []
    for wall in walls:
        d = wall.way
        ends = shapely.points([np.array(wall.a) - d * 0.012, np.array(wall.b) + d * 0.012])
        hits = tree.query(ends, predicate="dwithin", distance=0.004)[0]
        free = [n for n in (0, 1) if n not in hits]
        inner = shapely.points([np.array(wall.a) + d * 0.02, np.array(wall.b) - d * 0.02])
        crossed = tree.query(inner, predicate="intersects")
        turned = {int(n) for n, w in crossed.T
                  if walls[w].id != wall.id and abs(walls[w].way @ d) < 0.9
                  and walls[w].long > wall.thick * 1.5}
        for n in free:
            if n not in turned:
                loose.append((wall, n))
    out = []
    for wall, n in loose:
        runs = _runs(wall, [])
        if not runs:
            continue
        run = runs[0]
        flip = (wall.way[0], wall.way[1]) < (0, 0)
        at_start = (n == 0) != flip
        own = cad._WallRun(run.direction, run.low, run.high, run.start, run.end)
        for gap in cad._find_gaps([own], whole):
            if (gap.end <= run.start + 1e-6) == at_start:
                out.append(gap)
    return out


def with_model(items: list, data: dict, cut=()) -> Items:
    """The lines of an edited plan together with its walls."""
    out = Items(items)
    try:
        out.model = model(data)
        out.cut = frozenset(str(h)[:16] for h in cut)
    except (KeyError, TypeError, ValueError, IndexError, AttributeError, OverflowError) as exc:
        raise DrawingError("The edited plan is not valid.") from exc
    return out


def _runs(wall: Element, openings: list[Element]) -> list[cad._WallRun]:
    """The solid pieces of a wall between its openings."""
    d = wall.way
    if (d[0], d[1]) < (0, 0):  # the reader has directions between 0 and 180 degrees
        d = -d
    n = np.array([-d[1], d[0]])
    middle = float(n @ wall.a)
    lo, hi = sorted((float(d @ wall.a), float(d @ wall.b)))
    cuts = sorted(tuple(sorted((float(d @ o.a), float(d @ o.b)))) for o in openings)
    out, at = [], lo
    for p, q in [*cuts, (hi, hi)]:
        if p - at > 0.01:
            out.append(cad._WallRun((float(d[0]), float(d[1])), middle - wall.thick / 2,
                                    middle + wall.thick / 2, at, p))
        at = max(at, q)
    return out


@dataclass
class _Line:
    """Runs that stand in one line, and the openings between them."""

    way: tuple[float, float]
    low: float
    high: float
    start: float
    end: float
    parts: list = field(default_factory=list)


def _lines(plan: cad.Layout) -> list[_Line]:
    """The straight walls of a plan, each through all the openings in it."""
    out: list[_Line] = []
    rows: dict[tuple, list] = {}
    for run in plan.runs:
        d = run.direction
        rows.setdefault((round(d[0], 4), round(d[1], 4)), []).append(run)
    shapes = [o.footprint for o in plan.openings]
    tree = shapely.STRtree(shapes) if shapes else None
    for runs in rows.values():
        d = runs[0].direction
        lines: list[_Line] = []
        for run in sorted(runs, key=lambda r: (r.start, -r.end)):
            for line in lines:
                if abs(run.low - line.low) > EVEN or abs(run.high - line.high) > EVEN:
                    continue
                if run.start > line.end + 0.02:
                    gap = run.strip(line.end, run.start)
                    near = tree.query(gap, predicate="intersects") if tree is not None else []
                    shut = safe.union_all([shapes[n] for n in near], GRID) if len(near) else None
                    if shut is None or shut.intersection(gap).area < 0.8 * gap.area:
                        continue
                line.parts.append(run)
                line.end = max(line.end, run.end)
                break
            else:
                lines.append(_Line(d, run.low, run.high, run.start, run.end, [run]))
        out += lines
    return out


def take_apart(plan: cad.Layout, origin, per: float, box=None) -> Model:
    """The elements of a plan as it was read. Together they are ``plan.filled`` again."""
    made = Model({}, (float(origin[0]), float(origin[1])), float(per),
                 [float(v) for v in box] if box is not None else None, list(plan.warnings))
    whole = plan.filled
    lines = sorted(_lines(plan), key=lambda w: -(w.end - w.start) * (w.high - w.low))
    walls: list[Element] = []
    taken: list[Polygon] = []
    shapely.prepare(whole)
    bounds = np.zeros((len(lines), 4))
    for line in lines:
        d, n = np.array(line.way), np.array([-line.way[1], line.way[0]])
        middle, thick = (line.low + line.high) / 2, line.high - line.low
        start, end = _to_corners(line, whole, d, n, middle, thick)
        a, b = d * start + n * middle, d * end + n * middle
        strip = bar(a, b, thick)
        real = strip.intersection(whole)
        if real.area < 0.6 * strip.area or strip.area < 0.002:
            continue
        x0, y0, x1, y1 = strip.bounds
        b_ = bounds[:len(taken)]
        near = [taken[k] for k in np.flatnonzero((b_[:, 0] <= x1) & (b_[:, 2] >= x0)
                                                 & (b_[:, 1] <= y1) & (b_[:, 3] >= y0))]
        if near and safe.union_all(near, GRID).intersection(strip).area > 0.9 * strip.area:
            continue  # the same wall in two pairs of lines
        bounds[len(taken)] = strip.bounds
        taken.append(strip)
        walls.append(Element(made.fresh("wall"), "wall", _one(real, strip), _pt(a), _pt(b), thick))
    # Walls the reader had no pair of lines for, such as the legs of an L of concrete.
    rest = safe.difference(whole, safe.union_all(
        [*taken, *(o.footprint for o in plan.openings)], GRID), GRID) if taken else whole
    for part in cad._polygons(rest, 0.02):
        for a, b, thick in _bars(part):
            d = (b - a) / math.dist(a, b)
            n = np.array([-d[1], d[0]])
            line = _Line(_pt(d), 0, thick, float(d @ a), float(d @ b))
            start, end = _to_corners(line, whole, d, n, float(n @ a), thick)
            a, b = d * start + n * float(n @ a), d * end + n * float(n @ a)
            strip = bar(a, b, thick)
            taken.append(strip)
            walls.append(Element(made.fresh("wall"), "wall", _one(strip.intersection(whole), strip),
                                 _pt(a), _pt(b), thick))
    openings = []
    tree = shapely.STRtree(taken) if taken else None
    for o in plan.openings:
        openings.append(_opening(made, o, walls, tree))
    left = safe.difference(whole, safe.union_all(
        [e.shape for e in (*walls, *openings)], GRID), GRID) if walls or openings else whole
    blocks = []
    for part in cad._polygons(left, 0):
        if part.area < LEAST:  # goes with the wall it touches most
            n = _touching(part, walls, tree)
            if n is not None:
                joined = safe.union_all([walls[n].shape, part.buffer(GRID, join_style="mitre")],
                                        GRID).intersection(whole)
                walls[n] = replace(walls[n], shape=_one(joined, walls[n].shape))
                continue
        if part.area < 1e-5:
            continue
        a, b, thick = _middle(part)
        blocks.append(Element(made.fresh("block"), "block", part, a, b, thick))
    ways, seen = [], set()
    for gap in plan.gaps:
        strip = gap.run.strip(gap.start, gap.end)
        c = strip.centroid
        key = round(c.x, 2), round(c.y, 2), round(strip.area, 2)
        if gap.end - gap.start < 0.02 or key in seen:
            continue
        seen.add(key)
        ways.append(way(made, gap))
    walls, openings = _house(made, walls, openings, whole)
    made.elements = {e.id: e for e in (*walls, *openings, *blocks, *ways)}
    return made


def _house(made: Model, walls: list[Element], openings: list[Element], whole
           ) -> tuple[list[Element], list[Element]]:
    """Gives a door that fills the way from the end of a wall to the next corner a wall of its own.
    The reader sees no wall on its far side, but it stands in the one that runs on to it."""
    for i, o in enumerate(openings):
        if o.host or o.long < 0.3 or not 0.03 < o.thick < 0.6:
            continue
        d, middle = o.way, np.array([-o.way[1], o.way[0]])
        lo, hi = sorted((float(d @ o.a), float(d @ o.b)))
        level = float(middle @ o.a)
        beside = []
        for k, w in enumerate(walls):
            if abs(w.thick - o.thick) > 0.02 or abs(float(w.way @ d)) < 0.9998 or max(
                    abs(float(middle @ w.a) - level), abs(float(middle @ w.b) - level)) > 0.02:
                continue
            s, t = sorted((float(d @ w.a), float(d @ w.b)))
            if s < hi + 0.05 and t > lo - 0.05:
                beside.append((t - s, k))
        beside.sort(reverse=True)
        if beside:
            first = walls[beside[0][1]]
        else:
            first = Element(made.fresh("wall"), "wall", o.shape, o.a, o.b, o.thick)
        way, n = first.way, np.array([-first.way[1], first.way[0]])
        at = float(n @ first.a)
        parts = [first, o, *(walls[k] for _, k in beside[1:])]
        ends = [float(way @ p) for e in parts for p in (e.a, e.b)]
        line = _Line(_pt(way), at - first.thick / 2, at + first.thick / 2, min(ends), max(ends))
        start, end = _to_corners(line, whole, way, n, at, first.thick)
        a, b = way * start + n * at, way * end + n * at
        strip = bar(a, b, first.thick)
        found = safe.union_all([*(e.shape for e in parts), strip.intersection(whole)], GRID)
        wall = replace(first, a=_pt(a), b=_pt(b), shape=_one(found, strip))
        gone = {walls[k].id for _, k in beside[1:]}
        walls = [wall if w.id == first.id else w for w in walls if w.id not in gone]
        if not beside:
            walls.append(wall)
        openings = [replace(q, host=first.id) if j == i or q.host in gone else q
                    for j, q in enumerate(openings)]
    return walls, openings


def way(made: Model, gap: cad._Gap) -> Element:
    d = np.array(gap.run.direction)
    n = np.array([-d[1], d[0]])
    off = n * (gap.run.low + gap.run.high) / 2
    a, b, thick = d * gap.start + off, d * gap.end + off, gap.run.high - gap.run.low
    return Element(made.fresh("way"), "way", bar(a, b, thick), _pt(a), _pt(b), thick)


def _bars(part: Polygon) -> list[tuple]:
    """Straight walls in a solid piece: (a, b, thickness) of each. Columns are left out."""
    out = []
    todo = [part]
    while todo and len(out) < 60:
        piece = todo.pop()
        best = None
        rings = [np.array(r.coords) for r in (piece.exterior, *piece.interiors)]
        p = np.concatenate([r[:-1] for r in rings])
        q = np.concatenate([r[1:] for r in rings])
        run = q - p
        long = np.hypot(run[:, 0], run[:, 1])
        keep = np.flatnonzero(long > 0.15)
        if len(keep) > 200:  # no wall but a drawing of something
            continue
        for i in keep[np.argsort(-long[keep])]:
            if best is not None and long[i] <= best[0]:
                break
            d = run[i] / long[i]
            n = np.array([-d[1], d[0]])
            for j in keep:
                if d @ run[j] > -0.9999 * long[j]:
                    continue  # a face opposite runs the other way
                thick = abs(float(n @ (p[j] - p[i])))
                lo = max(0.0, float(d @ (q[j] - p[i])))
                hi = min(float(long[i]), float(d @ (p[j] - p[i])))
                if not 0.04 <= thick <= 0.7 or hi - lo < max(0.3, 1.6 * thick) or (
                        best is not None and hi - lo <= best[0]):
                    continue
                middle = p[i] + n * float(n @ (p[j] - p[i])) / 2
                a, b = middle + d * lo, middle + d * hi
                strip = bar(a, b, thick)
                if strip.intersection(piece).area > 0.985 * strip.area:
                    best = (hi - lo, a, b, thick, strip)
        if best is None:
            continue
        out.append(best[1:4])
        todo += cad._polygons(safe.difference(piece, best[4], GRID), 0.02)
    return out


def _pt(p) -> tuple[float, float]:
    return float(p[0]), float(p[1])


def _one(found, otherwise: Polygon) -> Polygon:
    parts = cad._polygons(found, 0)
    if not parts:
        return otherwise
    best = max(parts, key=lambda p: p.area)
    return best if best.area > 0.98 * sum(p.area for p in parts) else otherwise


def _to_corners(line: _Line, whole, d, n, middle, thick) -> tuple[float, float]:
    """The ends of a wall, through the wall it meets there, so that a corner is part of both."""
    out = []
    for at, way in ((line.start, -1.0), (line.end, 1.0)):
        far = at + way * 0.6
        ray = LineString([d * (at - way * 0.005) + n * middle, d * far + n * middle])
        reach = at
        for part in shapely.get_parts(ray.intersection(whole)):
            t = sorted(way * (shapely.get_coordinates(part) @ d))
            if t and t[0] <= way * at + 0.003:
                reach = way * t[-1]
        if 0.02 < abs(reach - at) < 0.59:
            piece = bar(d * at + n * middle, d * reach + n * middle, thick)
            if piece.intersection(whole).area > 0.97 * piece.area:
                at = reach
        out.append(at)
    return out[0], out[1]


def _opening(made: Model, o: cad.Opening, walls: list[Element], tree) -> Element:
    """The opening with the wall it stands in."""
    best, most = None, 0.0
    if tree is not None:
        for i in tree.query(o.footprint.buffer(0.02), predicate="intersects"):
            wall = walls[int(i)]
            over = wall.shape.intersection(o.footprint).area
            along = np.ptp(shapely.get_coordinates(o.footprint) @ wall.way)
            if over > most and along > 0.8 * o.width:
                best, most = wall, over
    if best is not None and most > 0.5 * o.footprint.area:
        d, c = best.way, shapely.get_coordinates(o.footprint)
        t = np.sort(c @ d)
        n = np.array([-d[1], d[0]])
        off = float(n @ best.a)
        a, b = d * t[0] + n * off, d * t[-1] + n * off
        return Element(made.fresh(o.kind), o.kind, o.footprint, _pt(a), _pt(b), best.thick,
                       best.id)
    a, b, thick = _middle(o.footprint)
    return Element(made.fresh(o.kind), o.kind, o.footprint, a, b, thick)


def _touching(part: Polygon, walls: list[Element], tree) -> int | None:
    if tree is None:
        return None
    near = part.buffer(0.002)
    found = tree.query(near, predicate="intersects")
    return int(max(found, key=lambda i: walls[int(i)].shape.intersection(near).area)) \
        if len(found) else None


def _middle(part: Polygon) -> tuple[tuple, tuple, float]:
    """Middle line and thickness of the smallest rectangle round a shape."""
    ring = part.minimum_rotated_rectangle
    if ring.geom_type != "Polygon":
        c = part.centroid
        return (c.x, c.y), (c.x, c.y), 0.0
    p = np.array(ring.exterior.coords)[:4]
    if math.dist(p[0], p[1]) < math.dist(p[1], p[2]):
        p = np.roll(p, -1, axis=0)
    return _pt((p[0] + p[3]) / 2), _pt((p[1] + p[2]) / 2), math.dist(p[1], p[2])


def at_point(made: Model, x: float, y: float, reach: float = 0.05) -> Element | None:
    """What a click means: an opening before its wall."""
    p = Point(x, y)
    near = [e for e in made.elements.values() if e.shape.distance(p) <= reach]
    order = {"door": 0, "window": 0, "block": 1, "wall": 2, "way": 3}
    return min(near, key=lambda e: (e.shape.distance(p) > 0, order[e.kind], e.shape.area),
               default=None)
