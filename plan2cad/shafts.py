"""Walls round pipe shafts and ducts, whose outlines are often drawn in a pen of their own.

A shaft is a closed outline with its name in it. The other face of its wall is mostly drawn too,
a little farther out but in some other pen, so that no wall was made of the two. The thickness is
then what is drawn. A side with nothing beside it gets a thin wall, and that is told.
"""

import math
import re

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize

from . import safe
from .scale import parse_room_size

NAME = re.compile(r"shaft|\bducts?\b", re.I)
_OTHER = re.compile(
    r"see|note|detail|size|area|schedule|section|as per|lvl|level|above|below|smoke", re.I)
_ROOM = re.compile(r"ledge|balcon|toilet|room|bath|kitchen|lobby|corridor|passage|lift|stair|"
                   r"hall|living|utility|wash|store|pantry|foyer", re.I)
WALL = (0.06, 0.32)  # from one face to the other
ASSUMED = 0.10  # no second line is drawn
_ROOMY = 0.5  # a narrower pipe chase is no room with walls of its own ...
BOARD = 0.05  # ... unless its size is written. Then it is boxed in.
_AREA = (0.03, 30.0)


def _sized(text: str) -> tuple[float, float] | None:
    tail = re.search(r"\d.*$", text)
    size = parse_room_size(tail[0]) if tail else None
    return tuple(sorted((size[0] / 1000, size[1] / 1000))) if size else None


def _fits(cell: Polygon, size: tuple[float, float]) -> bool:
    sides = np.array(cell.minimum_rotated_rectangle.exterior.coords)
    got = sorted(np.hypot(*np.diff(sides, axis=0)[:2].T).tolist())
    return all(abs(a - b) <= 0.03 for a, b in zip(got, size))


class Drawn:
    """The lines and closed outlines of the plan in metres."""

    def __init__(self, lines: list, rings: list):
        self.lines = np.array([line for line in lines if math.dist(*line) >= 0.05], dtype=float)
        self.shapes = shapely.linestrings(self.lines) if len(self.lines) else np.array([])
        self.tree = shapely.STRtree(self.shapes)
        self.rings = [r for r in rings if r.is_valid and _AREA[0] <= r.area <= _AREA[1]]
        self.ring_tree = shapely.STRtree(self.rings)

    def cell(self, at: Point, size, walls, doors, others: list) -> Polygon | None:
        """The outline round a name: the one of the written size, or else the smallest.

        ``others`` are the names of rooms and ledges, which are no part of a shaft. None means
        that nothing fits, or that walls and doors stand all round it already.
        """
        def pick(shapes: list) -> list:
            if size:
                return [p for p in shapes if _fits(p, size)]
            return [p for p in shapes if p.contains(at)
                    and not any(p.contains(o) for _, o in others)]

        reach = at.buffer(5).envelope
        standing = safe.union_all(
            [walls.intersection(reach), *(d.buffer(0.02) for d in doors if d.intersects(reach))],
            grid_size=0.001)
        for part in shapely.get_parts(reach.difference(standing)):
            if part.contains(at) and part.disjoint(reach.exterior) and (
                    _fits(part, size) if size else pick([part])):
                return None
        near = at.buffer(2.5 if size else 1.5).envelope
        rings = [self.rings[n] for n in self.ring_tree.query(near, predicate="intersects")]
        found = pick([r for r in rings if r.distance(at) <= 1.0])
        if not found:
            edge = walls.boundary.intersection(reach)
            near = np.sort(self.tree.query(reach, predicate="intersects"))
            near = near[self._unlike_hatching(near, edge)]
            if size and (one := self._box(at, size, self.lines[near], edge)):
                return one
            made = polygonize(safe.union_all([*self.shapes[near], edge], grid_size=0.001))
            found = pick([p for p in (Polygon(m.exterior) for m in made)
                          if p.contains(at) and _AREA[0] <= p.area <= _AREA[1]])
        return min(found, key=lambda p: (p.distance(at), p.area)) if found else None

    @staticmethod
    def _box(at: Point, size, lines: np.ndarray, edge) -> Polygon | None:
        """The box of the written size whose sides are drawn, whatever else crosses it."""
        more = [(p, q) for line in shapely.get_parts(edge)
                for p, q in zip(line.coords, line.coords[1:])]
        lines = np.concatenate([lines.reshape(-1, 2, 2), np.array(more).reshape(-1, 2, 2)])
        flat = np.abs(lines[:, 0] - lines[:, 1])
        rows = [lines[(flat[:, axis] <= 0.004) & (flat[:, 1 - axis] >= 0.05)] for axis in (0, 1)]
        places = [np.unique(r[:, 0, axis].round(3)) for axis, r in enumerate(rows)]

        def drawn(axis: int, place: float, low: float, high: float) -> float:
            row = rows[axis][np.abs(rows[axis][:, 0, axis] - place) <= 0.006][:, :, 1 - axis]
            done = total = 0.0
            for a, b in sorted((max(min(r), low), min(max(r), high)) for r in row.tolist()):
                a = max(a, done) if total else a
                if b > a:
                    total, done = total + b - a, b
            return total / (high - low)

        best = None
        for wide, deep in {size, size[::-1]}:
            pairs = []
            for axis, long in ((0, wide), (1, deep)):
                own, here = places[axis], (at.x, at.y)[axis]
                off = own[None, :] - own[:, None]
                pairs.append([(own[i], own[j]) for i, j in np.argwhere(np.abs(off - long) <= 0.012)
                              if own[i] - 0.6 <= here <= own[j] + 0.6])
            for x0, x1 in pairs[0]:
                for y0, y1 in pairs[1]:
                    sides = [drawn(0, x0, y0, y1), drawn(0, x1, y0, y1),
                             drawn(1, y0, x0, x1), drawn(1, y1, x0, x1)]
                    if min(sides) < 0.5 or sum(sides) < 3.2:
                        continue
                    shape = box(x0, y0, x1, y1)
                    rank = (shape.distance(at), -round(sum(sides), 1),
                            abs(x1 - x0 - wide) + abs(y1 - y0 - deep))
                    if best is None or rank < best[0]:
                        best = rank, shape
        return best[1] if best else None

    def _unlike_hatching(self, near, edge) -> np.ndarray:
        """Lines that run like a wall here, or that have few others beside them."""
        def angles(a) -> np.ndarray:
            return np.degrees(np.arctan2(a[:, 1, 1] - a[:, 0, 1], a[:, 1, 0] - a[:, 0, 0])) % 180

        def apart(a, b) -> np.ndarray:
            off = np.abs(a[:, None] - b[None, :])
            return np.minimum(off, 180 - off)

        along = [np.array([p, q]) for line in shapely.get_parts(edge)
                 for p, q in zip(line.coords, line.coords[1:]) if math.dist(p, q) >= 0.4]
        own = angles(self.lines[near])
        wall = angles(np.array(along)) if along else np.array([0.0, 90.0])
        return (apart(own, wall).min(axis=1) <= 2) | ((apart(own, own) <= 1).sum(axis=1) <= 3)

    def beside(self, a, b, out, least: float = WALL[0]) -> float | None:
        """How far off the next line runs along a-b on the side of ``out``."""
        long = math.dist(a, b)
        way = (b - a) / long
        reach = Polygon([a + out * least, b + out * least, b + out * WALL[1],
                         a + out * WALL[1]])
        rows = []
        for p, q in self.lines[self.tree.query(reach, predicate="intersects")]:
            off = float((p - a) @ out), float((q - a) @ out)
            low, high = sorted((float((p - a) @ way), float((q - a) @ way)))
            low, high = max(low, 0.0), min(high, long)
            if high > low and abs(off[0] - off[1]) <= 0.012 * max(math.dist(p, q), 0.5):
                rows.append((sum(off) / 2, low, high))
        rows.sort()
        for off, *_ in rows:  # the nearest one first
            done = total = 0.0
            for low, high in sorted(r[1:] for r in rows if 0 <= r[0] - off <= 0.01):
                if high > max(low, done):
                    total, done = total + high - max(low, done), high
            if total >= 0.6 * long and least <= off <= WALL[1]:
                return off
        return None


def _reach(at, way, solid) -> float:
    line = LineString([at + way * 0.04, at + way * WALL[1]])
    far = line.intersection(solid)
    return 0.04 if far.is_empty else 0.04 + far.distance(Point(line.coords[0])) + 0.01


def walls(texts: list, lines: list, rings: list, doors: list, solid) -> tuple[list, int]:
    """What is missing of the walls round every shaft, and how many sides had to be assumed.

    ``texts`` are (words, place), ``doors`` the outlines of doors and windows, all in metres.
    """
    whole = solid.envelope.buffer(0.5)
    names = [(text, at) for text, at in texts if NAME.search(text) and not _OTHER.search(text)
             and len(text) <= 40 and whole.contains(at)]
    if not names:
        return [], 0
    sizes = [(size, at) for text, at in texts if (size := _sized(text))]
    others = [(text, at) for text, at in texts if _ROOM.search(text) and not NAME.search(text)]
    drawn = Drawn(lines, rings)
    cells: list[Polygon] = []
    sized = []
    for text, at in names:
        size = _sized(text) if "x" in text.lower().replace("ex", "") else None
        close = min(sizes, key=lambda s: s[1].distance(at), default=None)
        if size is None and close and close[1].distance(at) <= 0.6:
            size = close[0]
        cell = drawn.cell(at, size, solid, doors, others)
        if cell is not None and (size or cell.distance(solid) <= 0.4) and not any(
                c.intersection(cell).area > 0.5 * min(c.area, cell.area) for c in cells):
            cells.append(cell)
            sized.append(size is not None)
    return around(cells, drawn, doors, solid, sized=sized) if cells else ([], 0)


def around(cells: list, drawn: Drawn, doors: list, solid, least: float = WALL[0],
           assume: bool = True, sized: list | None = None) -> tuple[list, int]:
    """Walls where the sides of the cells have none. A side with one line only is assumed.

    ``sized`` tells for each cell whether its size is written.
    """
    # Only what stands near a shaft matters: a hospital has thousands of other corners.
    near = shapely.union_all([c.buffer(0.6) for c in cells])
    shapely.prepare(near)
    doors = [d for d in doors if near.intersects(d)]
    fat = safe.intersection(solid, near, 0.0005).buffer(0.03)
    shapely.prepare(fat)
    held = safe.union_all([fat, *(d.buffer(0.06) for d in doors)], grid_size=0.001)
    inside = safe.union_all([c.buffer(-0.01) for c in cells], grid_size=0.001)
    bands, shapes, assumed = [], [], 0
    for cell, known in zip(cells, sized or [False] * len(cells)):
        ring = shapely.geometry.polygon.orient(cell.simplify(0.01))
        points = np.array(ring.exterior.coords)
        width = 2 * cell.area / max(cell.length / 2, 0.01)
        starts, ends = {}, {}  # corner of the ring: the wall that starts or ends there
        for a, b in zip(points, points[1:]):
            long = math.dist(a, b)
            if long < 0.1:
                continue
            way = (b - a) / long
            out = np.array([way[1], -way[0]])  # the ring runs against the clock
            for part in shapely.get_parts(LineString([a, b]).difference(held)):
                if part.length < 0.08:
                    continue
                p, q = sorted(map(np.array, part.coords), key=lambda r: float((r - a) @ way))
                thick = drawn.beside(p, q, out, least)
                if thick is None:
                    narrow = width < _ROOMY
                    if not assume or (not known and (narrow or part.length < 0.3)):
                        continue
                    thick = BOARD if narrow else ASSUMED
                    assumed += 1
                bands.append((p, q, way, out * thick))
                if math.dist(p, a) < 0.01:
                    starts[tuple(a.round(3))] = out * thick
                if math.dist(q, b) < 0.01:
                    ends[tuple(b.round(3))] = out * thick
        for at in starts.keys() & ends.keys():
            one, two = ends[at], starts[at]
            if one[0] * two[1] - one[1] * two[0] > 0:  # an outer corner
                shapes.append(Polygon([at, at + one, at + one + two, at + two]))
    if not bands:
        return [], 0
    standing = safe.union_all([safe.intersection(solid, near, 0.0005), *(
        Polygon([p, q, q + deep, p + deep]) for p, q, _, deep in bands)], grid_size=0.0005)
    for p, q, way, deep in bands:
        # On to the next wall if one stands close by, and always a little longer, as it ends
        # where the band round a wall begins.
        p, q = (end + side * _reach(end + deep / 2, side, standing)
                for end, side in ((p, -way), (q, way)))
        shapes.append(Polygon([p, q, q + deep, p + deep]))
    made = safe.difference(safe.union_all(shapes, grid_size=0.001),
                           safe.union_all([inside, *doors], grid_size=0.001), 0.001)
    parts = [p for p in shapely.get_parts(made) if isinstance(p, Polygon) and p.area > 0.002]
    return parts, assumed
