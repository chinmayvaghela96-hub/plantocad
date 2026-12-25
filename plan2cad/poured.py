"""Plans whose walls are filled solid, with the size of every room written in it.

Indian presentation drawings look like this: black walls on coloured floors, furniture and
plants everywhere, no dimension lines and no scale. The written room sizes say which fill
is the wall and how large the drawing is: only one scale makes many rooms fit at once.
"""

import math
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box
from shapely.strtree import STRtree

from .model import HOLE, Item
from .scale import parse_room_size

_NEAR = 60  # wall faces looked at round a room name
_SAME = 0.006  # how far the two sides of a room may differ in scale


def _strips(items: list[Item], page: tuple[float, float] | None) -> dict[str, list]:
    """(outlines, shape) of everything filled with one colour that could be wall."""
    largest = 0.5 * page[0] * page[1] if page else math.inf
    groups: dict[str, list] = defaultdict(list)
    holes: dict[str, list] = defaultdict(list)
    for item in items:
        if not (item.filled and item.closed and item.kind == "poly" and len(item.pts) >= 4):
            continue
        fill, hole = item.fill.removesuffix(HOLE), item.fill.endswith(HOLE)
        shade = [float(v) for v in fill.split(",")] if _numbers(fill) else []
        if len(shade) in (1, 3) and min(shade) > 0.9 or len(item.pts) > 400:
            continue
        shape = Polygon(item.pts)
        if not shape.is_valid or not shape.length or shape.envelope.area > largest:
            continue
        tone = ",".join([fill] * 3) if len(shade) == 1 else fill
        if hole:
            holes[tone].append((item, shape))
            continue
        # A wall runs along the paper's edges; plants and lettering do not.
        straight = sum(
            math.dist(a, b) for a, b in item.segments()
            if min(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 0.01 * math.dist(a, b)
        )
        if straight >= 0.8 * shape.length:
            groups[tone].append(((item,), shape))
    for tone, inner in holes.items():
        tree = STRtree([s for _, s in inner])
        for n, (outline, shape) in enumerate(groups[tone]):
            mine = [inner[i] for i in tree.query(shape, predicate="contains")]
            if mine:
                cut = shape.difference(shapely.union_all([s for _, s in mine]))
                groups[tone][n] = ((*outline, *(i for i, _ in mine)), cut)
    return groups


def _numbers(text: str) -> bool:
    return bool(text) and all(v.replace(".", "", 1).isdigit() for v in text.split(","))


class _Faces:
    """Wall faces standing upright and lying flat, nearest first round any point."""

    def __init__(self, solid) -> None:
        self.parts = np.array([p for p in shapely.get_parts(solid) if p.area > 0], dtype=object)
        shapely.prepare(self.parts)
        self.tree = STRtree(self.parts)
        rings = [
            r for p in shapely.get_parts(solid) if isinstance(p, Polygon)
            for r in (p.exterior, *p.interiors)
        ]
        faces = []
        for ring in rings:
            points = list(ring.coords)
            for (ax, ay), (bx, by) in zip(points, points[1:]):
                size = math.dist((ax, ay), (bx, by))
                if size and abs(ax - bx) <= 0.01 * size:
                    faces.append((0, (ax + bx) / 2, min(ay, by), max(ay, by)))
                elif size and abs(ay - by) <= 0.01 * size:
                    faces.append((1, (ay + by) / 2, min(ax, bx), max(ax, bx)))
        self.faces = np.array(faces, dtype=float).reshape(-1, 4)

    def covered(self, room: Polygon) -> float:
        """Square units of wall inside a room."""
        found = self.parts[self.tree.query(room, predicate="intersects")]
        return float(shapely.area(shapely.intersection(found, room)).sum())

    def round(self, p: tuple[float, float]) -> tuple[list, list, list, list]:
        """Faces (place, from, to) to the left, right, below and above of a point."""
        out = []
        for axis in (0, 1):
            rows = self.faces[self.faces[:, 0] == axis][:, 1:]
            here, there = p[axis], p[1 - axis]
            aside = np.maximum(0, np.maximum(rows[:, 1] - there, there - rows[:, 2]))
            order = np.argsort(np.hypot(rows[:, 0] - here, aside))[:_NEAR]
            rows = rows[order]
            out += [rows[rows[:, 0] < here].tolist(), rows[rows[:, 0] > here].tolist()]
        return tuple(out)


def _fits(size: tuple[float, float], p: tuple[float, float], faces: _Faces) -> list[tuple]:
    """(mm per unit, longer side in units) for every empty rectangle of these proportions."""
    left, right, below, above = faces.round(p)
    tall = [(d, u) for d in below for u in above]
    if not tall:
        return []
    heights = np.array([u[0] - d[0] for d, u in tall])
    found = {}
    for a in left:
        for b in right:
            wide = b[0] - a[0]
            for w, h in {size, size[::-1]}:
                k = w / wide
                for n in np.flatnonzero(np.abs(heights * k / h - 1) <= _SAME).tolist():
                    d, u = tall[n]
                    # All four walls must stand along the room, not somewhere past its end.
                    if min(a[2], b[2]) <= d[0] or max(a[1], b[1]) >= u[0]:
                        continue
                    if min(d[2], u[2]) <= a[0] or max(d[1], u[1]) >= b[0]:
                        continue
                    key = (round(a[0], 1), round(b[0], 1), round(d[0], 1), round(u[0], 1))
                    found[key] = (wide, heights[n], w, h, a[0], d[0], b[0], u[0])
    out = []
    for wide, high, w, h, x0, y0, x1, y1 in found.values():
        room = box(x0, y0, x1, y1).buffer(-0.02 * min(wide, high), join_style="mitre")
        if faces.covered(room) <= 0.02 * room.area:
            out.append(((w * wide + h * high) / (wide * wide + high * high), max(wide, high)))
    return out


def _spans(item: Item, faces: _Faces) -> list[float]:
    """Free lengths between the walls on both sides of a room name, level and upright."""
    (x, y), out = item.text_center(), set()
    for axis, here, there, reach in ((0, x, y, 3 * item.h), (1, y, x, item.w / 2)):
        rows = faces.faces[faces.faces[:, 0] == axis][:, 1:]
        for part in (-1, -0.5, 0, 0.5, 1):
            at = there + part * reach
            hit = rows[(rows[:, 1] < at) & (at < rows[:, 2])][:, 0]
            low, high = hit[hit < here], hit[hit > here]
            if len(low) and len(high):
                out.add(float(high.min() - low.max()))
    return list(out)


def _scale_of(votes: list[list[tuple]], labels: list, spans: list) -> tuple[float, int, float]:
    """(mm per unit, whole rooms agreeing, lead over the next best scale), or zeros.

    A room open to one side has only one length to compare and counts for half. Three rooms
    are proof, or two when no other room says anything else.
    """
    flat = sorted((math.log(k), n, size) for n, fits in enumerate(votes) for k, size in fits)
    runs, end = [], 0
    for start in range(len(flat)):
        while end < len(flat) and flat[end][0] - flat[start][0] <= _SAME:
            end += 1
        inside = flat[start:end]
        whole = {v[1] for v in inside}
        if len(whole) < 2:
            continue
        middle = _middle(inside)
        k = math.exp(middle)
        half = sum(
            any(abs(span * k / side - 1) <= _SAME for span in spans[n] for side in size)
            for n, (size, _) in enumerate(labels) if n not in whole
        )
        runs.append((len(whole) + half / 2, len(whole), middle, len(whole) + half))
    if not runs:
        return 0.0, 0, 0.0
    score, whole, middle, touched = max(runs)
    rival = max((r[0] for r in runs if abs(r[2] - middle) > 3 * _SAME), default=1)
    if (score < 3 and touched < len(labels)) or score < 1.4 * rival:
        return 0.0, 0, 0.0
    return math.exp(middle), whole, score


def _middle(votes: list[tuple]) -> float:
    """The scale in the middle, where a long room says more than a short one."""
    votes, half = sorted(votes), sum(v[2] for v in votes) / 2
    for vote in votes:
        half -= vote[2]
        if half <= 0:
            break
    return vote[0]


def find(
    items: list[Item], page: tuple[float, float] | None = None, bare: float | None = None,
    known: float | None = None,
) -> dict | None:
    """The filled walls and the scale that the written room sizes prove, or None.

    ``known`` is a scale already certain; the rooms then only have to confirm it.
    """
    labels = [
        (size, item) for item in items
        if item.kind == "text" and (size := parse_room_size(item.text, bare))
    ]
    if len(labels) < 3:
        return None
    best = None
    for members in _strips(items, page).values():
        shapes = [s for _, s in members if 2 * s.area / s.length < 0.03 * max(page or (1e9,))]
        if not shapes or _columns(shapes):
            continue
        # Only what stands round the named rooms: not the title block.
        solid = shapely.union_all(shapes)
        faces = _Faces(solid)
        votes = [_fits(size, item.text_center(), faces) for size, item in labels]
        if known:
            votes = [[v for v in fits if abs(v[0] / known - 1) <= _SAME] for fits in votes]
        k, whole, score = _scale_of(votes, labels, [_spans(item, faces) for _, item in labels])
        if whole < 0.12 * len(labels):  # a few rooms fit anything by chance
            continue
        if not best or score > best["score"]:
            best = {"mm_per_unit": k, "agree": whole, "of": len(labels), "score": score,
                    "members": members}
    if not best:
        return None
    best["feet"] = sum("'" in i.text or "\u2019" in i.text for _, i in labels) > len(labels) / 2
    best["walls"] = _walls(best.pop("members"), best["mm_per_unit"],
                           [item.text_center() for _, item in labels])
    return best


def _columns(shapes: list) -> bool:
    """Is this fill only columns between walls that are drawn as lines? Those are all short."""
    long = sum(s.area for s in shapes if s.length ** 2 / s.area >= 36)  # longer than 7 to 1
    return long < 0.3 * sum(s.area for s in shapes)


def _walls(members: list, k: float, rooms: list) -> set[int]:
    """Walls and columns by their thickness in the building, near the named rooms."""
    around = shapely.multipoints(rooms).envelope.buffer(8000 / k)
    out, pillars = {}, []
    for outlines, shape in members:
        thick = 2 * shape.area / shape.length * k
        if not around.intersects(shape):
            continue
        ids = tuple(item.id for item in outlines)
        if 40 <= thick <= 600 and shape.length * k / 2 >= 300 + 3 * thick:
            out[ids] = shape
        elif 40 <= thick <= 300 and len(ids) == 1 and len(outlines[0].pts) == 4:
            pillars.append((ids, shape))
    if not out:
        return set()
    # Squares in the colour of the walls are columns when they are as thick as a wall.
    thin = min(2 * s.area / s.length for s in out.values()) * k
    tree = STRtree(list(out.values()))
    for ids, shape in pillars:
        x0, y0, x1, y1 = shape.bounds
        if min(x1 - x0, y1 - y0) * k >= max(100, thin) and max(x1 - x0, y1 - y0) * k <= 1500 and (
            len(tree.query(Point(shape.centroid), predicate="dwithin", distance=6000 / k))
        ):
            out[ids] = shape
    return {number for ids in out for number in ids}
