"""Convert a 2D DXF floor plan into a 3D COLLADA (.dae) model SketchUp can import.

Pipeline: read linework per layer -> work out the drawing unit -> pair parallel wall
faces into solid walls -> locate doors/windows in those walls -> extrude -> write DAE.

Everything after reading works in metres, with the plan on X/Y and Z up.
"""

import math
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from statistics import median
from xml.sax.saxutils import escape, quoteattr

import ezdxf.transform
import numpy as np
import shapely
from ezdxf.entities import LWPolyline
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from . import safe

Vec2 = tuple[float, float]
Segment = tuple[Vec2, Vec2]

_UNIT_NAMES = {
    "mm": "millimetres", "cm": "centimetres", "m": "metres", "in": "inches", "ft": "feet"
}
UNIT_TO_METRES = {"mm": 0.001, "cm": 0.01, "m": 1.0, "in": 0.0254, "ft": 0.3048}
_INSUNITS = {1: "in", 2: "ft", 4: "mm", 5: "cm", 6: "m"}

MIN_WALL_THICKNESS = 0.05
MAX_WALL_THICKNESS = 0.40
THICKEST_WALL = 0.46  # insulated or 18 inch walls, when they are a good part of the plan
SINGLE_LINE_WALL_THICKNESS = 0.15
MIN_OPENING = 0.35
MAX_OPENING = 6.5  # a garage door; an unmarked gap this wide is never taken for one
DOOR_HEIGHT = 2.1
WINDOW_SILL = 0.9
WINDOW_HEAD = 2.1
SLAB_THICKNESS = 0.1

_ANGLE_TOLERANCE = math.radians(0.5)
_OFFSET_TOLERANCE = 0.005
_GRID = 0.001
_ARC_STEP_DEGREES = 7.5
_MAX_BLOCK_DEPTH = 8
_MAX_SEGMENTS = 200_000

_IGNORED_LAYER = re.compile(
    r"text|dim|anno|iden|hatch|patt|furn|tile|finish|title|elev|section|defpoints", re.I
)
_WINDOW_NAME = re.compile(r"window|glaz|(?<![a-z])(win|wdw)(?![a-z])", re.I)
_DOOR_NAME = re.compile(r"door|shutter", re.I)
_WALL_NAME = re.compile(r"wall|partition|brick|masonry|column|pillar", re.I)
# Schedule marks such as D1 / W2 are commonly used as the block name itself.
_DOOR_MARK = re.compile(r"^D\d{0,2}$", re.I)
_WINDOW_MARK = re.compile(r"^W\d{1,2}$", re.I)


class CadConversionError(Exception):
    """The drawing could not be converted; the message is safe to show the user."""


class WallLayerNotFoundError(CadConversionError):
    """No layer looked like walls. Carries the layers the user can choose from."""

    def __init__(self, message: str, layers: list[str]) -> None:
        super().__init__(message)
        self.layers = layers


@dataclass
class Opening:
    kind: str  # "door" | "window"
    footprint: Polygon
    width: float


@dataclass
class CadModel:
    dae: str
    unit: str
    unit_guessed: bool
    wall_layers: list[str]
    wall_count: int
    door_count: int
    window_count: int
    width_m: float
    length_m: float
    height_m: float
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Reading the DXF
# --------------------------------------------------------------------------- #


@dataclass
class _Linework:
    """Plan geometry in raw drawing units."""

    by_layer: dict[str, list[Segment]] = field(default_factory=dict)
    # Each symbol is one door/window block, kept whole: (kind, segments).
    symbols: list[tuple[str, list[Segment]]] = field(default_factory=list)
    closed: dict[str, list[list[Segment]]] = field(default_factory=dict)  # closed outlines
    segment_count: int = 0

    def count(self, number: int) -> None:
        self.segment_count += number
        if self.segment_count > _MAX_SEGMENTS:
            raise CadConversionError(
                "This drawing is too large to convert. Save just the floor plan as its own DXF."
            )

    def add(self, layer: str, segments: list[Segment]) -> None:
        self.count(len(segments))
        self.by_layer.setdefault(layer, []).extend(segments)
        if len(segments) >= 4 and segments[0][0] == segments[-1][1]:
            self.closed.setdefault(layer, []).append(segments)


def _symbol_kind(name: str) -> str | None:
    if _IGNORED_LAYER.search(name):
        return None
    if _WINDOW_NAME.search(name):
        return "window"
    if _DOOR_NAME.search(name):
        return "door"
    return None


def _block_kind(block_name: str, layer: str) -> str | None:
    if _DOOR_MARK.match(block_name):
        return "door"
    if _WINDOW_MARK.match(block_name):
        return "window"
    return _symbol_kind(block_name) or _symbol_kind(layer)


def _chain(points: Iterable) -> list[Segment]:
    pts = [(float(p[0]), float(p[1])) for p in points]
    return [(a, b) for a, b in zip(pts, pts[1:]) if a != b]


def _arc_vertices(entity):
    start = entity.dxf.get("start_angle", 0) if entity.dxftype() == "ARC" else 0
    span = entity.dxf.end_angle - start if entity.dxftype() == "ARC" else 360
    if not span:
        return []
    sweep = span % 360 or 360
    steps = max(2, math.ceil(sweep / _ARC_STEP_DEGREES))
    angles = [start + sweep * i / steps for i in range(steps + 1)]
    if sweep == 360:
        angles[-1] = start  # close exactly, even when sin(360 degrees) is not zero
    return entity.vertices(angles)


def _entity_segments(entity) -> list[Segment]:
    kind = entity.dxftype()
    if kind == "LINE":
        return _chain([entity.dxf.start, entity.dxf.end])
    if kind in ("ARC", "CIRCLE"):
        # Step by angle, not by chord error, so that the two faces of a curved wall get
        # matching parallel chords. vertices() also resolves mirrored blocks.
        return _chain(_arc_vertices(entity))
    if kind in ("LWPOLYLINE", "POLYLINE", "MLINE"):
        return [s for part in entity.virtual_entities() for s in _entity_segments(part)]
    if kind in ("SPLINE", "ELLIPSE"):
        curve = entity.construction_tool()
        steps = 24
        if kind == "ELLIPSE":
            return _chain(curve.vertices(curve.params(steps)))
        return _chain(curve.approximate(steps))
    return []


def _block_parts(insert, outer):
    """Keep the whole matrix for nested inserts. A shear cannot be stored in an INSERT."""
    block = insert.block()
    if outer is None and (block is None or not any(e.dxftype() == "INSERT" for e in block)):
        return insert.virtual_entities(), None
    matrix = insert.matrix44()
    return block or (), matrix if outer is None else matrix @ outer


def _transformed(entity, matrix):
    kind = entity.dxftype()
    if kind in ("LWPOLYLINE", "POLYLINE") and entity.has_arc:
        for part in entity.virtual_entities():
            yield from _transformed(part, matrix)
    elif kind in ("ARC", "CIRCLE", "ELLIPSE") and not matrix.is_cartesian:
        # Under shear the transformed axes need not be perpendicular. Sample before mapping.
        if kind == "ELLIPSE":
            curve = entity.construction_tool()
            samples = curve.vertices(curve.params(49))
        else:
            samples = _arc_vertices(entity)
        points = [(v.x, v.y) for v in matrix.transform_vertices(samples)]
        if len(points) > 1:
            poly = LWPolyline.new(dxfattribs=entity.graphic_properties())
            poly.closed = points[0] == points[-1]
            poly.set_points(points[:-1] if poly.closed else points)
            yield poly
    else:
        _, copies = ezdxf.transform.copies([entity], matrix)
        yield from copies


def _read_linework(doc) -> _Linework:
    hidden = {
        layer.dxf.name.lower() for layer in doc.layers if layer.is_off() or layer.is_frozen()
    }
    work = _Linework()

    def collect(entities: Iterable, parent_layer: str | None, depth: int, matrix=None) -> Iterator:
        for entity in entities:
            layer = entity.dxf.get("layer", "0")
            if layer == "0" and parent_layer:
                layer = parent_layer  # layer 0 inside a block takes the insert's layer
            if layer.lower() in hidden or entity.dxf.get("invisible", 0):
                continue
            if entity.dxftype() == "INSERT":
                if depth >= _MAX_BLOCK_DEPTH:
                    raise CadConversionError("Flatten deeply nested blocks before converting.")
                yield from expand(entity, layer, depth, matrix)
                continue
            segments = (_entity_segments(entity) if matrix is None else
                        [s for e in _transformed(entity, matrix) for s in _entity_segments(e)])
            if segments:
                yield layer, segments

    def expand(insert, layer: str, depth: int, matrix) -> Iterator:
        kind = _block_kind(insert.dxf.name, layer)
        for single in insert.multi_insert() if insert.mcount > 1 else [insert]:
            parts, transform = _block_parts(single, matrix)
            children = collect(parts, layer, depth + 1, transform)
            if kind:
                segments = []
                for _, part in children:
                    work.count(len(part))
                    segments.extend(part)
                if segments:
                    work.symbols.append((kind, segments))
            else:
                yield from children

    for layer, segments in collect(doc.modelspace(), None, 0):
        work.add(layer, segments)
    return work


# --------------------------------------------------------------------------- #
# Walls
# --------------------------------------------------------------------------- #


def _stretch(line: list[Vec2], offset: float, start: float, end: float) -> list[Vec2]:
    """The part of a face between two positions; level beyond its ends."""
    if not line:
        return [(start, offset), (end, offset)]
    t, o = zip(*line)
    first, last = np.interp([start, end], t, o)
    inner = [p for p in line if start + _GRID < p[0] < end - _GRID]
    return [(start, float(first)), *inner, (end, float(last))]


@dataclass
class _WallRun:
    """A straight wall: the strip between two paired faces."""

    direction: Vec2
    low: float  # offsets of both faces along the normal
    high: float
    start: float  # extent along the direction
    end: float
    # The faces exactly as drawn, as (position, offset): real walls are rarely quite
    # parallel, and flattening them would move corners by millimetres.
    low_line: list[Vec2] = field(default_factory=list, repr=False)
    high_line: list[Vec2] = field(default_factory=list, repr=False)

    @property
    def thickness(self) -> float:
        return self.high - self.low

    def strip(self, start: float, end: float) -> Polygon:
        (dx, dy) = self.direction
        corners = [
            *_stretch(self.low_line, self.low, start, end),
            *_stretch(self.high_line, self.high, start, end)[::-1],
        ]
        return Polygon([(t * dx - o * dy, t * dy + o * dx) for t, o in corners])

    @property
    def footprint(self) -> Polygon:
        return self.strip(self.start, self.end)

    def along(self, point: Vec2) -> float:
        return point[0] * self.direction[0] + point[1] * self.direction[1]


@dataclass
class _Face:
    offset: float
    start: float
    end: float
    free: list[tuple[float, float]] = field(default_factory=list)
    parts: set[int] = field(default_factory=set)  # which connected outlines it belongs to
    line: list[Vec2] = field(default_factory=list)  # as drawn: (position, offset)

    def extend(self, start: float, first: float, end: float, last: float) -> None:
        """Carry the drawn line on past its current end."""
        if end <= self.end + 1e-9:
            return
        if start < self.end:
            first += (last - first) * (self.end - start) / (end - start)
            start = self.end
        if start - self.end > 1e-6 or abs(first - self.line[-1][1]) > 1e-6:
            self.line.append((max(start, self.end + 1e-6), first))
        self.line.append((end, last))
        self.end = end


def _group_faces(
    segments: list[Segment], outlines: list[int] | None = None
) -> Iterator[tuple[Vec2, list[_Face]]]:
    """Group segments by direction, merging collinear pieces that touch."""
    angled = []
    for index, (a, b) in enumerate(segments):
        length = math.dist(a, b)
        if length < 0.01:
            continue
        angle = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
        angled.append((angle, length, a, b, outlines[index] if outlines else 0))
    # Longest first: hand-drawn walls are often a fraction of a degree off, and each must
    # join the main direction it belongs to, whichever side of it it leans.
    angled.sort(key=lambda item: -item[1])
    angles = np.array([item[0] for item in angled])
    waiting = np.ones(len(angled), dtype=bool)
    groups: list[list] = []
    for first in range(len(angled)):
        if not waiting[first]:
            continue
        lean = np.abs((angles - angles[first] + math.pi / 2) % math.pi - math.pi / 2)
        members = np.nonzero(waiting & (lean <= _ANGLE_TOLERANCE))[0]
        waiting[members] = False
        groups.append([angled[n] for n in members])

    for group in groups:
        angle = max(group, key=lambda item: item[1])[0]
        dx, dy = math.cos(angle), math.sin(angle)
        raw = []
        for _, _, a, b, outline in group:
            ta, tb = a[0] * dx + a[1] * dy, b[0] * dx + b[1] * dy
            oa, ob = -a[0] * dy + a[1] * dx, -b[0] * dy + b[1] * dx
            if ta > tb:
                ta, tb, oa, ob = tb, ta, ob, oa
            raw.append(((oa + ob) / 2, ta, tb, outline, oa, ob))
        raw.sort()

        rows: list[list] = []
        for item in raw:
            if rows and item[0] - rows[-1][0][0] <= _OFFSET_TOLERANCE:
                rows[-1].append(item)
            else:
                rows.append([item])

        faces: list[_Face] = []
        for row in rows:
            row.sort(key=lambda item: item[1])
            current = None
            for offset, start, end, outline, first, last in row:
                if current and start <= current.end + _OFFSET_TOLERANCE:
                    current.extend(start, first, end, last)
                    current.parts.add(outline)
                    continue
                if current:
                    faces.append(current)
                current = _Face(offset, start, end, parts={outline},
                                line=[(start, first), (end, last)])
            faces.append(current)
        for face in faces:
            face.free = [(face.start, face.end)]
        faces.sort(key=lambda face: face.offset)
        yield (dx, dy), faces


def _subtract(intervals: list[tuple[float, float]], start: float, end: float):
    result = []
    for low, high in intervals:
        if end <= low or start >= high:
            result.append((low, high))
            continue
        if start - low > _GRID:
            result.append((low, start))
        if high - end > _GRID:
            result.append((end, high))
    return result


def _pair_walls(
    segments: list[Segment],
    outlines: list[int] | None = None,
    furniture: set[int] = frozenset(),
    halves: bool = False,
) -> list[_WallRun]:
    """Walls up to THICKEST_WALL, if those above the usual limit are a quarter of them all.

    One pair of lines that far apart is more likely a shelf in a cupboard. ``halves`` is for
    lines that are known to be walls: a third line beside a wall is then its other half.
    """
    runs = _pairs(segments, outlines, furniture, THICKEST_WALL, halves)
    thick = sum(r.end - r.start for r in runs if r.thickness > MAX_WALL_THICKNESS)
    if thick and thick < 0.25 * sum(r.end - r.start for r in runs):
        return _pairs(segments, outlines, furniture, MAX_WALL_THICKNESS, halves)
    return runs


def _pairs(segments, outlines, furniture, thickest: float, halves=False) -> list[_WallRun]:
    """Pair parallel faces, closest first, using each stretch of a face only once.

    Closest-first is what stops the two sides of a narrow shaft or passage from being
    mistaken for a wall: their real partners are nearer and claim them beforehand.
    ``outlines`` says which connected outline each segment is part of; faces of the same
    outline pair first, and ``furniture`` outlines last, so a bed standing near a wall
    cannot take the wall's own face.
    """
    runs: list[_WallRun] = []
    for direction, faces in _group_faces(segments, outlines):
        pairs = []
        offsets, starts, ends = (
            np.array([getattr(face, name) for face in faces])
            for name in ("offset", "start", "end")
        )
        first = np.searchsorted(offsets, offsets + MIN_WALL_THICKNESS, side="left")
        last = np.searchsorted(offsets, offsets + thickest, side="right")
        for i, a in enumerate(faces):
            near = slice(first[i], last[i])
            shared = np.minimum(ends[near], a.end) - np.maximum(starts[near], a.start)
            for j in np.nonzero(shared > 0.02)[0]:
                b = faces[first[i] + j]
                rank = 0 if a.parts & b.parts else 1
                if a.parts <= furniture or b.parts <= furniture:
                    rank = 2
                pairs.append((rank, round(b.offset - a.offset, 3), a, b))
        pairs.sort(key=lambda item: item[:2])
        for *_, a, b in pairs:
            shared = [
                (max(p[0], q[0]), min(p[1], q[1]))
                for p in a.free
                for q in b.free
                if min(p[1], q[1]) - max(p[0], q[0]) > 0.02
            ]
            for start, end in shared:
                run = _WallRun(direction, a.offset, b.offset, start, end, a.line, b.line)
                # A slanted line that is drawn twice, once in full and once in part, is no wall.
                (_, low), *_, (_, last) = _stretch(a.line, a.offset, start, end)
                (_, high), *_, (_, top) = _stretch(b.line, b.offset, start, end)
                if max(high - low, top - last) < MIN_WALL_THICKNESS / 2:
                    continue
                runs.append(run)
                a.free = _subtract(a.free, start, end)
                b.free = _subtract(b.free, start, end)
        if halves:
            runs += _second_leaves(direction, faces, pairs, runs, segments)
    return runs


def _second_leaves(direction, faces: list[_Face], pairs: list, runs: list[_WallRun],
                   segments: list[Segment]) -> list[_WallRun]:
    """The other half of a wall that is drawn as three lines, as between two homes.

    The line in the middle belongs to both halves, but the pairing uses it only once.
    A fourth line just beside them makes it a row of steps, boards or hatching, and a line
    that ends in the open is the line of a dimension. One that goes on behind a door does not.
    """
    (dx, dy), tree, across = direction, None, None

    def joined(face: _Face) -> bool:
        nonlocal tree, across
        if tree is None:
            ends = np.array(segments, dtype=float)
            way = ends[:, 1] - ends[:, 0]
            size = np.maximum(np.hypot(way[:, 0], way[:, 1]), 1e-9)
            across = np.abs(way[:, 0] * dy - way[:, 1] * dx) / size > 0.3
            tree = STRtree(shapely.linestrings(ends))
        return all(across[tree.query(Point(t * dx - o * dy, t * dy + o * dx),
                                     predicate="dwithin", distance=0.03)].any()
                   or any(f is not face and abs(f.offset - face.offset) < 0.004
                          and 0 <= (f.start - t if ahead else t - f.end) <= 1.3 for f in faces)
                   for t, o, ahead in ((face.start, face.line[0][1], False),
                                       (face.end, face.line[-1][1], True)))

    def row(low: float, high: float, start: float, end: float) -> bool:
        reach = 1.5 * (high - low) / 2
        return any(low - reach < f.offset < low - 0.02 or high + 0.02 < f.offset < high + reach
                   for f in faces if min(f.end, end) - max(f.start, start) > 0.3 * (end - start))

    built = defaultdict(list)  # offset of a face: the walls beside it
    for run in runs:
        if run.direction == direction:
            built[run.low].append((1, run))
            built[run.high].append((-1, run))
    more = []
    for rank, gap, a, b in pairs:
        if rank == 2 or not MIN_WALL_THICKNESS <= gap <= 0.3:
            continue
        for shared, lone, side in ((a, b, -1), (b, a, 1)):
            for way, run in built.get(shared.offset, ()):
                # The wall stands on the other side of the shared line, and is about as thick.
                if way != side or abs(run.thickness - gap) > max(0.02, 0.2 * gap):
                    continue
                for low, high in list(lone.free):
                    start = max(low, run.start, shared.start)
                    end = min(high, run.end, shared.end)
                    if end - start < 0.4 or row(min(a.offset, run.low), max(b.offset, run.high),
                                                start, end) or not joined(lone):
                        continue
                    half = _WallRun(direction, a.offset, b.offset, start, end, a.line, b.line)
                    if half.footprint.area < 0.5 * gap * (end - start):
                        continue  # the same slanted line, drawn twice
                    more.append(half)
                    lone.free = _subtract(lone.free, start, end)
    return more


def _paired_share(segments: list[Segment], runs: list[_WallRun]) -> float:
    # A PDF may draw the same line several times; it counts once.
    faces = [face for _, group in _group_faces(segments) for face in group]
    total = sum(end - start for face in faces for start, end in face.free)
    return 2 * sum(run.end - run.start for run in runs) / total if total else 0.0


def _fill_junctions(segments: list[Segment], runs: list[_WallRun],
                    outlines: Iterable[list[Segment]] = ()) -> BaseGeometry:
    """Union the wall strips and fill the small corner/T-junction squares between them."""
    strips = [run.footprint for run in runs]
    tree = STRtree(strips)
    lines = shapely.linestrings(segments) if segments else np.empty(0, dtype=object)
    linework = safe.union_all(
        [*lines, *shapely.get_exterior_ring(strips)],
        grid_size=_GRID,
    )
    solid = safe.union_all(strips, grid_size=_GRID)
    shapely.prepare(solid)
    patches = []
    cells = shapely.get_parts(shapely.polygonize(shapely.get_parts(linework)))
    for cell in cells[~shapely.contains(solid, shapely.point_on_surface(cells))]:
        near = tree.query(cell, predicate="dwithin", distance=0.005)
        if len(near) == 0:
            continue
        thickness = max(runs[i].thickness for i in near)
        corners = list(cell.minimum_rotated_rectangle.exterior.coords)
        sides = sorted((math.dist(corners[0], corners[1]), math.dist(corners[1], corners[2])))
        if sides[0] <= thickness * 1.1 + 0.005 and sides[1] <= thickness * 2.5:
            patches.append(cell)
    patches += _unfinished_joints(runs, lines)
    solid = safe.union_all([solid, *patches], grid_size=_GRID)
    return _tidy(safe.union_all([solid, *_thick_parts(outlines, solid)], grid_size=_GRID))


def _thick_parts(outlines: Iterable[list[Segment]], solid: BaseGeometry) -> list[Polygon]:
    """Columns that are one outline with the wall beside them and thicker than any wall.

    Inside a closed outline around walls only small pieces without a wall may be left, and the
    outline itself must go round them; the inside of a duct has wall faces round it instead.
    """
    outlines = [lines for lines in outlines if len(lines) >= 4]
    if not outlines:
        return []
    out = []
    # In pieces, so that every outline meets only the walls beside it.
    walls = np.array(_polygons(solid.buffer(0.002, join_style="mitre"), 0), dtype=object)
    tree = STRtree(walls)
    for lines in outlines:
        ring = Polygon([a for a, _ in lines])
        if not ring.is_valid or ring.area < 0.05:
            continue
        beside = walls[np.sort(tree.query(ring, predicate="intersects"))]
        left = _polygons(ring.difference(MultiPolygon(beside.tolist())), 0.02)
        if not left or sum(p.area for p in left) > 0.6 * ring.area:
            continue
        edge = ring.exterior.buffer(0.01)
        for part in left:
            x0, y0, x1, y1 = part.bounds
            if max(x1 - x0, y1 - y0) > 1.5:
                break
            if part.exterior.intersection(edge).length < 0.5 * part.exterior.length:
                break
        else:
            out += [p.buffer(0.003, join_style="mitre").intersection(ring) for p in left]
    return out


def with_cast(solid: BaseGeometry, shapes: list[Polygon]) -> BaseGeometry:
    """Columns, shear walls and lift cores that are drawn solid need no pair of faces.

    A piece in which one can stand is a coloured floor, not concrete, and a long bar that
    touches nothing belongs to the title of the sheet.
    """
    def bar(s) -> bool:
        x0, y0, x1, y1 = s.bounds
        return (max(x1 - x0, y1 - y0) > 2.5 and s.area > 0.95 * s.minimum_rotated_rectangle.area
                and s.distance(solid) > 0.3)

    shapes = [shapely.make_valid(s) if not s.is_valid else s for s in shapes]
    missing = [s for s in shapes if s.area >= 0.05 and s.buffer(-0.65).is_empty and not bar(s)
               and safe.difference(s, solid, _GRID).area > 0.05 * s.area]
    return _tidy(safe.union_all([solid, *missing], grid_size=_GRID)) if missing else solid


def _unfinished_joints(runs: list[_WallRun], lines: np.ndarray) -> list[Polygon]:
    """Where one face runs on and the other stops briefly, too short to be an opening.

    This is an inner line that was trimmed a little before the wall it should meet.
    """
    by_face: dict[int, list[tuple[_WallRun, float]]] = defaultdict(list)
    for run in runs:
        by_face[id(run.low_line)].append((run, run.high))
        by_face[id(run.high_line)].append((run, run.low))
    tree = None
    patches = []
    for sharing in by_face.values():
        sharing.sort(key=lambda item: item[0].start)
        for (a, other_a), (b, other_b) in zip(sharing, sharing[1:]):
            if not 0 < b.start - a.end < MIN_OPENING or abs(other_a - other_b) > 0.03:
                continue
            strip = a.strip(a.end, b.start)
            inside = strip.buffer(-0.01, join_style="mitre")
            if tree is None:
                tree = STRtree(lines)
            if inside.is_empty or not len(tree.query(inside, predicate="intersects")):
                patches.append(strip)
    return patches


def _tidy(shape: BaseGeometry) -> BaseGeometry:
    """Close hairline seams and drop slivers left by rounding."""
    closed = shape.buffer(0.003, join_style="mitre").buffer(-0.003, join_style="mitre")
    return closed.simplify(0.002)


def _polygons(shape: BaseGeometry, min_area: float = 0.002) -> list[Polygon]:
    parts = getattr(shape, "geoms", [shape])
    return [p for p in parts if isinstance(p, Polygon) and p.area >= min_area]


def _round_these(walls: BaseGeometry, gap: float, at: list[Point]) -> BaseGeometry:
    """Leaves out the groups of walls, too far from others to join them, that hold no place."""
    parts = np.array(_polygons(walls, 0), dtype=object)
    if len(parts) < 2 or not at:
        return walls
    # Two corners grown by half the gap with sharp ends stay inside boxes grown by three gaps.
    low, high = np.hsplit(shapely.bounds(parts) + np.array([-3, -3, 3, 3]) * gap, 2)
    group = np.arange(len(parts))

    def root(i: int) -> int:
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    boxes = shapely.box(*low.T, *high.T)
    for a, b in STRtree(boxes).query(boxes).T.tolist():
        if a < b:
            group[root(a)] = root(b)
    group = np.array([root(i) for i in range(len(parts))])
    spots = shapely.get_coordinates(at)
    keep = np.zeros(len(parts), dtype=bool)
    for number in np.unique(group):
        mine = group == number
        least, most = low[mine].min(0), high[mine].max(0)
        keep[mine] = ((spots >= least) & (spots <= most)).all(1).any()
    return walls if keep.all() else MultiPolygon(parts[keep].tolist())


def _without_slits(walls: BaseGeometry, gap: float) -> BaseGeometry:
    """Fills the holes narrower than ``gap``. Growing by half of it would close them anyway, and
    hatching makes thousands of them."""
    out = []
    for part in _polygons(walls, 0):
        holes = part.interiors
        if len(holes):
            low_x, low_y, high_x, high_y = shapely.bounds(np.array(holes, dtype=object)).T
            open_ones = np.minimum(high_x - low_x, high_y - low_y) > gap
            if not open_ones.all():
                part = Polygon(part.exterior, [h for h, keep in zip(holes, open_ones) if keep])
        out.append(part)
    return MultiPolygon(out)


def rooms_within(walls: BaseGeometry, gap: float, at: list[Point] | None = None
                 ) -> list[Polygon]:
    """The spaces these walls enclose when every opening up to ``gap`` metres is closed.

    With ``at`` only those near one of these places, which is much faster on a busy sheet.

    The walls grow by half the gap; what is left inside then grows back to the walls.
    """
    if at is not None:
        if not at:
            return []
        walls = _round_these(walls, gap, at)
    # Each wall by itself and then together: ten times faster than all of them in one go.
    parts = np.array(_without_slits(walls, gap).geoms, dtype=object)
    thick = shapely.union_all(shapely.buffer(parts, gap / 2, join_style="mitre"))
    rings = [Polygon(ring) for part in _polygons(thick) for ring in part.interiors]
    if at is not None:
        if not rings:
            return []
        near = STRtree(at).query(rings, predicate="dwithin", distance=gap)[0]
        rings = [rings[i] for i in sorted(set(near))]
    # A right corner is 0.71 of the gap away. A longer point would stick out through an opening.
    # Match Polygon.buffer's 16 segments per quadrant on the rounded corners.
    square = shapely.buffer(rings, gap / 2, join_style="mitre", quad_segs=16)
    rounded = shapely.buffer(rings, 0.75 * gap, quad_segs=16)
    return [room for shape in shapely.intersection(square, rounded) for room in _polygons(shape)]


# --------------------------------------------------------------------------- #
# Units
# --------------------------------------------------------------------------- #


def _scale(segments: list[Segment], factor: float) -> list[Segment]:
    return [((a[0] * factor, a[1] * factor), (b[0] * factor, b[1] * factor)) for a, b in segments]


def _extent(segments: list[Segment]) -> float:
    xs = [p[0] for s in segments for p in s]
    ys = [p[1] for s in segments for p in s]
    return max(max(xs) - min(xs), max(ys) - min(ys))


def _detect_unit(insunits: int, walls: list[Segment]) -> tuple[str, bool]:
    """Return (unit, guessed). Trust the file's unit only if the building size is sane."""
    size = _extent(walls)
    declared = _INSUNITS.get(insunits)
    if declared and 2.0 <= size * UNIT_TO_METRES[declared] <= 300.0:
        return declared, False

    best: tuple[float, str] | None = None
    for unit, factor in UNIT_TO_METRES.items():
        metres = size * factor
        if not 2.0 <= metres <= 300.0:
            continue
        score = abs(math.log(metres / 14.0))
        runs = _pair_walls(_scale(walls, factor))
        if runs:
            thickness = median(run.thickness for run in runs)
            score += 2 * abs(math.log(thickness / 0.2))
        else:
            score += 4
        if best is None or score < best[0]:
            best = (score, unit)
    if best is None:
        raise CadConversionError(
            "Could not work out the drawing's units. Choose the unit it was drawn in and retry."
        )
    return best[1], True


# --------------------------------------------------------------------------- #
# Doors and windows
# --------------------------------------------------------------------------- #


def _cluster(segments: list[Segment], reach: float = 0.03) -> list[list[Segment]]:
    """Split loose door/window linework into separate symbols by proximity."""
    if not segments:
        return []
    lines = [LineString(s) for s in segments]
    blobs = _polygons(shapely.union_all(shapely.buffer(lines, reach)), 0)
    tree = STRtree(blobs)
    groups: dict[int, list[Segment]] = {}
    for segment, line in zip(segments, lines):
        groups.setdefault(int(tree.nearest(line)), []).append(segment)
    return list(groups.values())


@dataclass
class _Gap:
    run: _WallRun
    start: float
    end: float


def _find_gaps(runs: list[_WallRun], solid: BaseGeometry, niches: list[_Gap] | None = None
               ) -> list[_Gap]:
    """Free stretches from the end of each wall to the next wall straight ahead.

    Those with solid wall right behind them are put in ``niches`` instead.
    """
    parts = _polygons(solid, 0)
    tree = STRtree(parts)
    gaps = []
    for run in runs:
        for origin, sign in ((run.start, -1), (run.end, 1)):
            far = origin + sign * MAX_OPENING
            low, high = sorted((origin + sign * 0.01, far))
            middle = (run.low + run.high) / 2
            dx, dy = run.direction
            ray = LineString(
                [(t * dx - middle * dy, t * dy + middle * dx) for t in (low, high)]
            )
            hits = [
                run.along(point)
                for i in tree.query(ray, predicate="intersects")
                for point in shapely.get_coordinates(ray.intersection(parts[i])).tolist()
            ]
            if not hits:
                continue
            reach = min(hits, key=lambda t: abs(t - origin))
            if abs(reach - origin) >= MIN_OPENING:
                gap = _Gap(run, *sorted((origin, reach)))
                if not _is_niche(gap, parts, tree):
                    gaps.append(gap)
                elif niches is not None:
                    niches.append(gap)
    return gaps


def _doorways(gaps: list[_Gap], solid: BaseGeometry) -> list[Polygon]:
    """Gaps with nothing drawn in them, between two walls in line: the floor goes on there."""
    out = []
    for gap in gaps:
        if gap.end - gap.start > 2.5:
            continue
        sides = (gap.run.strip(gap.start - 0.12, gap.start - 0.01),
                 gap.run.strip(gap.end + 0.01, gap.end + 0.12))
        if all(0 < 0.8 * side.area <= solid.intersection(side).area for side in sides):
            out.append(gap.run.strip(gap.start, gap.end))
    return out


def _is_niche(gap: _Gap, parts: list[Polygon], tree: STRtree) -> bool:
    """Solid wall right behind the free stretch: nobody passes and no light comes in.

    The wall must be solid 40 and 100 mm deep, because a balcony door has a handrail behind it.
    """
    dx, dy = gap.run.direction

    def solid(offset: float) -> bool:
        back = LineString([(t * dx - offset * dy, t * dy + offset * dx)
                           for t in (gap.start, gap.end)])
        behind = sum(back.intersection(parts[i]).length
                     for i in tree.query(back, predicate="intersects"))
        return behind >= 0.9 * back.length

    low, high = gap.run.low, gap.run.high
    return (solid(low - 0.04) and solid(low - 0.1)) or (solid(high + 0.04) and solid(high + 0.1))


def _overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    shared = min(a[1], b[1]) - max(a[0], b[0])
    return max(0.0, shared) / (max(a[1], b[1]) - min(a[0], b[0]))


class _Indexed:
    """Gaps or wall runs with a spatial index, so each symbol only checks its neighbours."""

    def __init__(self, items: list, footprints: list[Polygon]) -> None:
        self._items = items
        self._tree = STRtree(footprints)

    def near(self, shape: BaseGeometry) -> list:
        found = self._tree.query(shape, predicate="dwithin", distance=0.05)
        return [self._items[i] for i in sorted(found)]


def _stands_in(segments: list[Segment], gaps: _Indexed) -> list[_Gap]:
    """The gaps that a door symbol fills, or at least stands in with a leaf of its own."""
    points = [p for s in segments for p in s]
    out = []
    for gap in gaps.near(MultiLineString(segments)):
        along = [gap.run.along(p) for p in points]
        low, high = min(along), max(along)
        if _overlap((low, high), (gap.start, gap.end)) >= 0.6 or (
                high - low >= 0.5 and gap.start - 0.1 <= low and high <= gap.end + 0.1):
            out.append(gap)
    return out


def _filled_gaps(kind: str, lines: list[Segment], gaps: list[_Gap]
                 ) -> tuple[list[Opening], list[Segment]]:
    """Gaps with glass or a sliding door drawn in them from end to end, and the lines left over.

    Taken out before lines that touch are put together, because the edge of a terrace or a
    garden may be drawn with the same pen and run into the window.
    """
    if not lines or not gaps:
        return [], lines
    shapes = shapely.linestrings(lines)
    tree = STRtree(shapes)
    found: list[Opening] = []
    used: set[int] = set()
    for gap in sorted(gaps, key=lambda g: g.end - g.start):
        size = gap.end - gap.start
        if size > MAX_OPENING:
            continue
        zone = gap.run.strip(gap.start - 0.06, gap.end + 0.06).buffer(0.06)
        spans, own = [], []
        for i in tree.query(zone, predicate="covers"):
            a, b = sorted(gap.run.along(p) for p in lines[i])
            own.append(int(i))
            if b - a >= 0.98 * shapes[i].length and b - a >= 0.1:
                spans.append((max(a, gap.start), min(b, gap.end)))
        if not spans or used & set(own):
            continue
        covered, at = 0.0, gap.start
        for a, b in sorted(spans):
            covered += max(0.0, b - max(a, at))
            at = max(at, b)
        if covered >= 0.9 * size:
            used |= set(own)
            found.append(Opening(kind, gap.run.strip(gap.start, gap.end), size))
    return found, [s for i, s in enumerate(lines) if i not in used]


def _shared_gaps(symbols: list[tuple[str, list[Segment]]], gaps: list[_Gap],
                 index: _Indexed) -> tuple[list[Opening], set[int]]:
    """A door with a window beside it, both in one gap of the wall."""
    beside: dict[int, list[tuple[float, float, str, int]]] = {}
    number = {id(gap): n for n, gap in enumerate(gaps)}
    for n, (kind, segments) in enumerate(symbols):
        points = [p for s in segments for p in s]
        for gap in index.near(MultiLineString(segments)):
            along = [gap.run.along(p) for p in points]
            low, high = min(along), max(along)
            if high - low >= 0.25 and gap.start - 0.1 <= low and high <= gap.end + 0.1:
                beside.setdefault(number[id(gap)], []).append((low, high, kind, n))
    found: list[Opening] = []
    used: set[int] = set()
    for g, group in sorted(beside.items()):
        gap, group = gaps[g], sorted(group)
        width = gap.end - gap.start
        if len(group) < 2 or used & {n for *_, n in group}:
            continue
        parts: list[list] = []
        for low, high, kind, _ in group:
            if parts and parts[-1][2] == kind and low - parts[-1][1] <= 0.1:
                parts[-1][1] = max(high, parts[-1][1])  # leaf, swing and frame of one door
            else:
                parts.append([low, high, kind])
        # The parts stand in a row and fill the gap.
        if any(b[0] < a[1] - 0.1 for a, b in zip(parts, parts[1:])) or (
                sum(b - a for a, b, _ in parts) < 0.8 * width):
            continue
        ends = [gap.start, *((a[1] + b[0]) / 2 for a, b in zip(parts, parts[1:])), gap.end]
        if len(parts) < 2 or min(b - a for a, b in zip(ends, ends[1:])) < 0.25:
            continue
        found += [Opening(kind, gap.run.strip(a, b), b - a)
                  for a, b, (_, _, kind) in zip(ends, ends[1:], parts)]
        used |= {n for *_, n in group}
    return found, used


def _has_leaf(opening: Opening, segments: list[Segment]) -> bool:
    """Does a line about as long as the opening stand out from it?"""
    for ends in segments:
        near, far = sorted(opening.footprint.distance(Point(p)) for p in ends)
        if near <= 0.12 and far >= 0.6 * opening.width and (
                math.dist(*ends) <= 1.3 * opening.width):
            return True
    return False


def _place_opening(
    kind: str, segments: list[Segment], gaps: _Indexed, runs: _Indexed
) -> Opening | None:
    shape = MultiLineString(segments)
    points = [p for s in segments for p in s]

    def span(run: _WallRun) -> tuple[float, float]:
        values = [run.along(p) for p in points]
        return min(values), max(values)

    # Usual case: the wall is broken at the opening, so the gap gives the exact width.
    best: tuple[float, _Gap] | None = None
    for gap in gaps.near(shape):
        score = _overlap(span(gap.run), (gap.start, gap.end))
        if score >= 0.6 and (best is None or score > best[0]):
            best = (score, gap)
    if best:
        gap = best[1]
        return Opening(kind, gap.run.strip(gap.start, gap.end), gap.end - gap.start)

    # Otherwise the symbol is drawn over an unbroken wall: cut the wall where the symbol
    # sits. Require most of its width to touch the wall so a door leaf that merely
    # stands next to a side wall does not cut that wall instead.
    cut: tuple[float, _WallRun, float, float] | None = None
    for run in runs.near(shape):
        zone = run.footprint.buffer(0.05)
        start, end = span(run)
        width = end - start
        inside = [run.along(p) for p in shapely.get_coordinates(shape.intersection(zone)).tolist()]
        if not MIN_OPENING <= width <= MAX_OPENING or not inside:
            continue
        if start < run.start - 0.05 or end > run.end + 0.05:
            continue
        cover = (max(inside) - min(inside)) / width
        depth = max(run.footprint.distance(Point(p)) for p in points)
        score = cover - 0.1 * depth
        if cover >= 0.8 and (cut is None or score > cut[0]):
            cut = (score, run, start, end)
    if cut:
        _, run, start, end = cut
        return Opening(kind, run.strip(start, end), end - start)
    return None


def _own_strips(
    kind: str, symbols: list[list[Segment]], solid: BaseGeometry, walls: list[Segment],
) -> list[Opening]:
    """Openings from side to side of a room, where no wall ends: the symbol gives the strip.

    With a wall line right beside it, it is part of that wall and not glass.
    """
    lines = [
        (math.dist(a, b), a, b) for segments in symbols for a, b in segments
        if MIN_OPENING <= math.dist(a, b) <= 8
        and solid.distance(Point(a)) <= 0.05 and solid.distance(Point(b)) <= 0.05
    ]
    out: list[Opening] = []
    for size, a, b in sorted(lines, reverse=True):
        dx, dy = (b[0] - a[0]) / size, (b[1] - a[1]) / size
        start, level = a[0] * dx + a[1] * dy, a[1] * dx - a[0] * dy
        offsets = []
        for _, p, q in lines:
            ends = sorted(r[0] * dx + r[1] * dy for r in (p, q))
            sides = [r[1] * dx - r[0] * dy - level for r in (p, q)]
            if abs(ends[0] - start) <= 0.05 and abs(ends[1] - start - size) <= 0.05 and (
                abs(sides[0] - sides[1]) <= 0.02 and abs(sides[0]) <= THICKEST_WALL
            ):
                offsets.append(sides[0])
        low, high = min(offsets), max(offsets)
        if not MIN_WALL_THICKNESS <= high - low <= THICKEST_WALL:
            continue
        strip = Polygon([
            (t * dx - o * dy, t * dy + o * dx)
            for t, o in ((start, level + low), (start + size, level + low),
                         (start + size, level + high), (start, level + high))
        ])
        beside = 0.0
        for p, q in walls:
            sides = [r[1] * dx - r[0] * dy - level for r in (p, q)]
            if abs(sides[0] - sides[1]) <= 0.05 * math.dist(p, q) and (
                low - 0.3 <= sides[0] <= high + 0.3
            ):
                along = sorted(r[0] * dx + r[1] * dy - start for r in (p, q))
                beside += max(0.0, min(along[1], size) - max(along[0], 0.0))
        if beside >= 0.6 * size:
            continue
        if solid.intersection(strip).area <= 0.1 * strip.area and not any(
            strip.intersection(o.footprint).area > 0.3 * strip.area for o in out
        ):
            out.append(Opening(kind, strip, size))
    return out


# --------------------------------------------------------------------------- #
# Extrusion and COLLADA output
# --------------------------------------------------------------------------- #

_MATERIALS = {
    "wall": (0.93, 0.91, 0.87, 1.0),
    "floor": (0.72, 0.70, 0.66, 1.0),
    "door": (0.50, 0.33, 0.20, 1.0),
    "glass": (0.60, 0.80, 0.90, 0.4),
    "stair": (0.80, 0.77, 0.71, 1.0),
    "rail": (0.27, 0.30, 0.34, 1.0),
}


@dataclass
class _Solid:
    name: str
    material: str
    polygon: Polygon
    bottom: float
    top: float
    group: str = ""  # the storey it belongs to, in a model of a whole building
    # A sloping handrail: bottom and top hold at x, y and change by gx, gy for each metre.
    tilt: tuple[float, float, float, float] | None = None
    # Its polygon stands upright, as a section does, and is drawn out from bottom to top.
    upright: bool = False
    mesh: tuple | None = None  # corners and faces, for a shape that is no prism, such as land


def _mesh(solid: _Solid) -> tuple[list[tuple[float, float, float]], list[list[int]]]:
    if solid.mesh:
        return solid.mesh
    polygon = shapely.geometry.polygon.orient(solid.polygon)  # outer CCW, holes CW
    rings = [list(r.coords)[:-1] for r in (polygon.exterior, *polygon.interiors)]
    index: dict[tuple[float, float], int] = {}
    vertices: list[tuple[float, float, float]] = []
    for ring in rings:
        for x, y, *_ in ring:
            if (x, y) not in index:
                index[(x, y)] = len(vertices)
                vertices += [(x, y, solid.bottom), (x, y, solid.top)]

    if solid.tilt:
        x0, y0, gx, gy = solid.tilt
        vertices = [(x, y, z + gx * (x - x0) + gy * (y - y0)) for x, y, z in vertices]

    faces: list[list[int]] = []
    for ring in rings:
        ids = [index[(p[0], p[1])] for p in ring]
        for a, b in zip(ids, ids[1:] + ids[:1]):
            faces.append([a, b, b + 1, a + 1])

    if len(rings) == 1 and len(rings[0]) == 4 and polygon.convex_hull.equals(polygon):
        caps = [[index[(p[0], p[1])] for p in rings[0]]]
    else:
        caps = []
        # Every corner is kept, also one halfway along a straight side, so the solid is closed.
        for triangle in shapely.constrained_delaunay_triangles(polygon).geoms:
            a, b, c = triangle.exterior.coords[:3]
            ids = [index[(p[0], p[1])] for p in (a, b, c)]
            turn = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            caps.append(ids if turn > 0 else ids[::-1])
    for cap in caps:
        faces.append([i + 1 for i in cap])
        faces.append(cap[::-1])
    if solid.upright:
        vertices = [(x, z, y) for x, y, z in vertices]
        faces = [face[::-1] for face in faces]
    return vertices, faces


def _write_dae(solids: list[_Solid], materials: dict | None = None) -> str:
    materials = materials or _MATERIALS
    out = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<COLLADA xmlns="http://www.collada.org/2005/11/COLLADASchema" version="1.4.1">',
        "<asset><contributor><authoring_tool>plan2cad</authoring_tool></contributor>",
        "<created>2000-01-01T00:00:00Z</created><modified>2000-01-01T00:00:00Z</modified>",
        '<unit name="meter" meter="1"/><up_axis>Z_UP</up_axis></asset>',
        "<library_effects>",
    ]
    for name, (r, g, b, a) in materials.items():
        transparency = (
            f'<transparent opaque="A_ONE"><color>1 1 1 {a}</color></transparent>'
            "<transparency><float>1</float></transparency>"
            if a < 1
            else ""
        )
        out.append(
            f'<effect id="{name}-fx"><profile_COMMON><technique sid="common"><lambert>'
            f"<diffuse><color>{r} {g} {b} 1</color></diffuse>{transparency}"
            "</lambert></technique></profile_COMMON></effect>"
        )
    out.append("</library_effects><library_materials>")
    for name in materials:
        out.append(
            f'<material id="{name}" name="{name}"><instance_effect url="#{name}-fx"/></material>'
        )
    out.append("</library_materials><library_geometries>")

    groups: dict[str, list[str]] = {}
    for i, solid in enumerate(solids):
        vertices, faces = _mesh(solid)
        gid = f"g{i}"
        positions = " ".join(f"{v:.4f}" for vertex in vertices for v in vertex)
        counts = " ".join(str(len(face)) for face in faces)
        indices = " ".join(str(v) for face in faces for v in face)
        out.append(
            f'<geometry id="{gid}" name={quoteattr(solid.name)}><mesh>'
            f'<source id="{gid}-p"><float_array id="{gid}-a" count="{len(vertices) * 3}">'
            f"{positions}</float_array><technique_common>"
            f'<accessor source="#{gid}-a" count="{len(vertices)}" stride="3">'
            '<param name="X" type="float"/><param name="Y" type="float"/>'
            '<param name="Z" type="float"/></accessor></technique_common></source>'
            f'<vertices id="{gid}-v"><input semantic="POSITION" source="#{gid}-p"/></vertices>'
            f'<polylist material="m" count="{len(faces)}">'
            f'<input semantic="VERTEX" source="#{gid}-v" offset="0"/>'
            f"<vcount>{counts}</vcount><p>{indices}</p></polylist></mesh></geometry>"
        )
        node = (
            f'<node id="n{i}" name={quoteattr(solid.name)}><instance_geometry url="#{gid}">'
            '<bind_material><technique_common><instance_material symbol="m" '
            f'target="#{escape(solid.material)}"/></technique_common></bind_material>'
            "</instance_geometry></node>"
        )
        groups.setdefault(solid.group, []).append(node)
    out.append('</library_geometries><library_visual_scenes><visual_scene id="scene">')
    for i, (name, nodes) in enumerate(groups.items()):
        # SketchUp makes one group per storey of these.
        out += [f'<node id="s{i}" name={quoteattr(name)}>', *nodes, "</node>"] if name else nodes
    out.append(
        '</visual_scene></library_visual_scenes><scene><instance_visual_scene url="#scene"/>'
        "</scene></COLLADA>"
    )
    return "\n".join(out)


def _opening_solids(opening: Opening, number: int, height: float) -> list[_Solid]:
    name = f"{opening.kind.title()} {number}"
    head = min(height, DOOR_HEIGHT if opening.kind == "door" else WINDOW_HEAD)
    sill = 0.0 if opening.kind == "door" else WINDOW_SILL
    if head <= sill:
        raise CadConversionError("Enter a wall height above the assumed window sill.")
    solids = []
    if height - head > 0.01:
        solids.append(_Solid(f"{name} lintel", "wall", opening.footprint, head, height))
    if sill:
        solids.append(_Solid(f"{name} sill", "wall", opening.footprint, 0.0, sill))

    # Panel: a thin strip along the middle of the opening.
    frame = opening.footprint
    if len(frame.exterior.coords) != 5:
        frame = frame.minimum_rotated_rectangle
    a, b, c, d = list(frame.exterior.coords)[:4]
    if abs(math.dist(a, b) - opening.width) > abs(math.dist(b, c) - opening.width):
        a, b, c, d = b, c, d, a
    thickness = math.dist(b, c)
    share = min(0.5, (0.04 if opening.kind == "door" else 0.02) / thickness / 2)

    def between(p, q, t):
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)

    panel = Polygon(
        [
            between(a, d, 0.5 - share),
            between(b, c, 0.5 - share),
            between(b, c, 0.5 + share),
            between(a, d, 0.5 + share),
        ]
    )
    material = "door" if opening.kind == "door" else "glass"
    solids.append(_Solid(name, material, panel, sill, head))
    return solids


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


@dataclass
class Layout:
    """Walls and openings of the plan in metres; ``origin`` is in drawing units."""

    solid: BaseGeometry  # walls before the openings are cut
    filled: BaseGeometry  # walls with every opening closed
    runs: list[_WallRun]
    gaps: list[_Gap]
    openings: list[Opening]
    origin: Vec2
    factor: float
    unit: str
    guessed: bool
    wall_layers: list[str]
    warnings: list[str]
    left: int = 0  # door and window symbols without a wall
    drawn: BaseGeometry | None = None  # ``filled`` without the walls added round shafts



def _once(openings: list[Opening]) -> list[Opening]:
    """Every door and window one time. One that is drawn on both faces of its wall, or twice on
    one place, was found twice; a slit beside a jamb is no door."""
    openings = [o for o in openings if o.width >= 0.15]
    if len(openings) < 2:
        return openings
    shapes = [o.footprint for o in openings]
    tree, gone = shapely.STRtree(shapes), set()
    out = list(openings)
    for i in sorted(range(len(out)), key=lambda n: -out[n].width):
        if i in gone:
            continue
        one = out[i]
        for j in tree.query(shapes[i].buffer(0.3)):
            other = out[j]
            if j == i or j in gone or other.kind != one.kind or other.width > one.width:
                continue
            c, d = one.footprint.centroid, other.footprint.centroid
            way = _long_side(one.footprint)
            gap = np.array([d.x - c.x, d.y - c.y])
            along, aside = abs(gap @ way), abs(gap[0] * way[1] - gap[1] * way[0])
            alike = other.width > 0.92 * one.width and abs(_long_side(other.footprint) @ way) > 0.99
            inside = other.footprint.intersection(one.footprint).area > 0.9 * other.footprint.area
            # A leaf that is drawn on the face of a wider door in the same wall.
            leaf = one.width > other.width and one.footprint.distance(
                other.footprint) < 0.03 and aside < 0.25 and along + other.width / 2 < \
                one.width / 2 + 0.05 and abs(_long_side(other.footprint) @ way) > 0.99
            if leaf:
                gone.add(int(j))
                continue
            if inside or alike and along < 0.1 * one.width and aside < 0.25:
                gone.add(int(j))
                if not inside:
                    whole = shapely.union(one.footprint, other.footprint).convex_hull
                    one = out[i] = Opening(one.kind, whole, one.width)
    return [o for n, o in enumerate(out) if n not in gone]


def _long_side(shape: Polygon) -> np.ndarray:
    p = shapely.get_coordinates(shape.minimum_rotated_rectangle)
    a, b = p[1] - p[0], p[2] - p[1]
    way = a if a @ a > b @ b else b
    return way / max(float(np.hypot(*way)), 1e-9)


def layout_dxf(
    content: bytes, *, unit: str = "auto", wall_layers: list[str] | None = None,
    cast: Iterable[list[Vec2]] = (),
) -> Layout:
    """``cast`` are the outlines of solid concrete in the units of the drawing."""
    try:
        from . import dxf_reader  # which needs this module itself

        doc = dxf_reader.opened(content)
        work = _read_linework(doc)
    except CadConversionError:
        raise
    except Exception as exc:
        raise CadConversionError(
            "This file could not be read as a DXF. In AutoCAD use Save As and pick a DXF type."
        ) from exc

    if not work.by_layer:
        raise CadConversionError("This DXF has no lines in model space to build walls from.")

    chosen = {name.lower() for name in wall_layers or []}
    walls_used = sorted(
        layer
        for layer in work.by_layer
        if (
            layer.lower() in chosen
            if chosen
            else _WALL_NAME.search(layer)
            and not _IGNORED_LAYER.search(layer)
            and not _symbol_kind(layer)
        )
    )
    if not walls_used:
        raise WallLayerNotFoundError(
            "Could not tell which layer holds the walls. Pick the wall layer and retry.",
            sorted(work.by_layer),
        )
    raw_walls = [s for layer in walls_used for s in work.by_layer[layer]]

    guessed = False
    if unit == "auto":
        unit, guessed = _detect_unit(int(doc.header.get("$INSUNITS", 0) or 0), raw_walls)
    if unit not in UNIT_TO_METRES:
        raise CadConversionError("Choose mm, cm, m, in or ft as the drawing unit.")
    factor = UNIT_TO_METRES[unit]

    # Move the plan to the origin first: survey coordinates are far enough away to
    # cost precision here and to make the model hard to find in SketchUp.
    ox = min(p[0] for s in raw_walls for p in s)
    oy = min(p[1] for s in raw_walls for p in s)

    def to_metres(segments: list[Segment]) -> list[Segment]:
        return [
            (
                ((a[0] - ox) * factor, (a[1] - oy) * factor),
                ((b[0] - ox) * factor, (b[1] - oy) * factor),
            )
            for a, b in segments
        ]

    warnings: list[str] = []
    if guessed:
        warnings.append(
            f"The file did not give a usable unit, so {_UNIT_NAMES[unit]} was assumed from "
            "the wall sizes. Check one known dimension in SketchUp."
        )

    walls = to_metres(raw_walls)
    runs = _pair_walls(walls, halves=True)
    if _paired_share(walls, runs) >= 0.3:
        solid = _fill_junctions(walls, runs, (
            to_metres(line) for layer in walls_used for line in work.closed.get(layer, [])))
    else:
        half = SINGLE_LINE_WALL_THICKNESS / 2
        runs = [
            _WallRun(direction, face.offset - half, face.offset + half, face.start, face.end)
            for direction, faces in _group_faces(walls)
            for face in faces
        ]
        solid = _tidy(
            safe.union_all(
                [LineString(s).buffer(half, cap_style="square") for s in walls], grid_size=_GRID
            )
        )
        warnings.append(
            "Walls are drawn as single lines, so they were given a thickness of "
            f"{SINGLE_LINE_WALL_THICKNESS * 1000:.0f} mm."
        )
    solid = with_cast(solid, [
        Polygon([((x - ox) * factor, (y - oy) * factor) for x, y in ring]) for ring in cast])
    if not _polygons(solid):
        raise CadConversionError("No walls could be built from the wall layer in this drawing.")

    niches: list[_Gap] = []
    gaps = _find_gaps(runs, solid, niches)
    niche_index = _Indexed(niches, [gap.run.strip(gap.start, gap.end) for gap in niches])
    no_runs = _Indexed([], [])
    gap_index = _Indexed(gaps, [gap.run.strip(gap.start, gap.end) for gap in gaps])
    run_index = _Indexed(runs, [run.footprint for run in runs])
    openings: list[Opening] = []
    symbols = [(kind, to_metres(segments)) for kind, segments in work.symbols]
    for kind in ("door", "window"):
        loose = [
            s
            for layer, segments in work.by_layer.items()
            if layer not in walls_used and _symbol_kind(layer) == kind
            for s in to_metres(segments)
        ]
        if kind == "window":
            # The edge of the floor or of the lintel is drawn across a doorway too.
            doorways = {id(gap) for what, group in symbols if what == "door"
                        for gap in _stands_in(group, gap_index)}
            openings, loose = _filled_gaps(kind, loose, [g for g in gaps if id(g) not in doorways])
        symbols += [(kind, group) for group in _cluster(loose)]

    shared, placed = _shared_gaps(symbols, gaps, gap_index)
    openings += shared
    unplaced: dict[str, list[list[Segment]]] = {}
    for n, (kind, segments) in enumerate(symbols):
        if n in placed:
            continue
        if _extent(segments) < MIN_OPENING:
            continue  # tags, handles and other small marks
        if kind == "door":
            # Two doors may touch each other: the one that is drawn across its gap stands there.
            near = gap_index.near(MultiLineString(segments))
            across, loose = _filled_gaps(kind, segments, near)
            # Steps of a stair fill gaps too, but no leaf stands at every one of them.
            if 1 <= len(across) <= 2 and all(_has_leaf(one, segments) for one in across):
                done = shapely.union_all([o.footprint for o in across]).buffer(0.05)
                others = [group for group in _cluster(loose, 0.01)
                          if not done.intersects(MultiLineString(group))]
                if others or len(across) > 1:
                    for one in across:
                        if not any(one.footprint.intersection(o.footprint).area
                                   > 0.3 * one.footprint.area for o in openings):
                            openings.append(one)
                    symbols += [(kind, group) for group in others]
                    continue
        opening = _place_opening(kind, segments, gap_index, run_index)
        if opening is None and kind == "door":
            # A step outside, drawn like a wall, makes a doorway look like a niche.
            opening = _place_opening(kind, segments, niche_index, no_runs)
            if opening and not _has_leaf(opening, segments):
                opening = None
        if opening is None:
            unplaced.setdefault(kind, []).append(segments)
        elif not any(
            opening.footprint.intersection(other.footprint).area > 0.3 * opening.footprint.area
            for other in openings
        ):
            openings.append(opening)
    left = 0
    for kind, groups in unplaced.items():
        found = [
            strip for strip in _own_strips(kind, groups, solid, walls)
            if not any(strip.footprint.intersection(other.footprint).area
                       > 0.3 * strip.footprint.area for other in openings)
        ]
        openings += found
        # The leaf of a door that was found, and tags or furniture away from the walls, are
        # nothing that is missing.
        done = shapely.union_all([o.footprint for o in openings]).buffer(0.1)
        left += sum(
            not done.intersects(shape) and solid.distance(shape) <= 0.1
            for shape in map(MultiLineString, groups)
        )
    if left:
        warnings.append(
            f"{left} door/window symbol(s) could not be matched to a wall and were left out."
        )
    if not symbols and not openings:
        warnings.append("No door or window layers were found, so wall gaps are left open.")

    filled = safe.union_all([solid, *(o.footprint for o in openings)], grid_size=_GRID)
    openings = _once(openings)
    return Layout(solid, filled, runs, gaps, openings, (ox, oy), factor, unit, guessed,
                  walls_used, warnings, left)


def solids_of(plan: Layout, wall_height_m: float) -> tuple[list[_Solid], list[str], dict]:
    """Floor slab, walls, doors and windows of one storey standing on 0; warnings; counts."""
    if not isinstance(wall_height_m, (int, float)) or not 0 < wall_height_m < math.inf:
        raise CadConversionError("Enter a positive, finite wall height in metres.")
    solid, filled, openings, warnings = plan.solid, plan.filled, plan.openings, list(plan.warnings)
    if openings:
        cutouts = shapely.union_all([o.footprint for o in openings])
        solid = safe.difference(solid, cutouts, _GRID)
    wall_parts = _polygons(solid)

    floor = safe.union_all([filled, *_doorways(plan.gaps, filled)], grid_size=_GRID)
    solids = [
        _Solid(f"Floor {i}", "floor", part, -SLAB_THICKNESS, 0.0)
        for i, part in enumerate(_polygons(shapely.union_all(  # one slab, also under a lift
            [Polygon(part.exterior) for part in _polygons(_tidy(floor))])), 1)
        if part.area >= 2.0
    ]
    if not solids:
        warnings.append("The outer walls do not close, so no floor slab was added.")
    solids += [
        _Solid(f"Wall {i}", "wall", part, 0.0, wall_height_m)
        for i, part in enumerate(wall_parts, 1)
    ]
    counts = {"door": 0, "window": 0, "wall": len(wall_parts)}
    if any(wall_height_m < (DOOR_HEIGHT if o.kind == "door" else WINDOW_HEAD) for o in openings):
        warnings.append("An assumed opening height was reduced to fit the wall. Check the heights.")
    for opening in openings:
        counts[opening.kind] += 1
        solids += _opening_solids(opening, counts[opening.kind], wall_height_m)
    # A sliver, or an outline that crosses itself, cannot be a solid.
    whole = [s for s in solids if s.polygon.is_valid and s.polygon.area >= 5e-4]
    return whole, warnings, counts


def convert_dxf(
    content: bytes,
    *,
    unit: str = "auto",
    wall_height_m: float = 3.0,
    wall_layers: list[str] | None = None,
) -> CadModel:
    return model_of(layout_dxf(content, unit=unit, wall_layers=wall_layers), wall_height_m)


def model_of(plan: Layout, wall_height_m: float) -> CadModel:
    solids, warnings, counts = solids_of(plan, wall_height_m)

    min_x, min_y, max_x, max_y = plan.filled.bounds
    return CadModel(
        dae=_write_dae(solids),
        unit=plan.unit,
        unit_guessed=plan.guessed,
        wall_layers=plan.wall_layers,
        wall_count=counts["wall"],
        door_count=counts["door"],
        window_count=counts["window"],
        width_m=round(max_x - min_x, 3),
        length_m=round(max_y - min_y, 3),
        height_m=wall_height_m,
        warnings=warnings,
    )
