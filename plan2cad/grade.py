"""Self-check: the finished 3D of a storey is laid back over the drawing it came from.

Nothing here changes the model. It counts what a careful person would compare by eye, and names
the places where the two do not agree.
"""

from __future__ import annotations

import math
import re

import numpy as np
import shapely
from shapely.geometry import LineString, Point

from . import cad_export as cad
from .marking import _ROOM_WORDS
from .model import DIMS, DOOR, PATTERN, WALL, WINDOW, Item

# How much each comparison counts. A plan without written sizes is graded on the rest.
_WEIGHT = {"sizes": 3.0, "rooms": 3.0, "lines": 2.0, "missed": 2.0, "openings": 1.5}
_SAYS = {
    "sizes": "written room sizes measured in the 3D",
    "rooms": "named rooms have a floor and walls around them",
    "lines": "metres of wall face lie on a drawn line",
    "missed": "metres of double line drawn like the walls became walls",
    "openings": "door and window symbols are in a wall",
}
# Not a room with walls all round, or not a room at all.
_OPEN = re.compile(r"balcon|terrace|verand|porch|otta|sit.?out|parking|garage|stair|lift|shaft|"
                   r"duct|garden|plan|wide|level|schedule|area|door|window|court|chowk", re.I)
_NEAR = 0.02
_WALL = (0.06, 0.45)  # thinnest and thickest pair of lines that can be a wall
_MOST = 12  # doubtful places named


def _covered(lines: list, zone) -> float:
    """Metres of these lines inside the zone."""
    if not lines:
        return 0.0
    return float(shapely.length(shapely.intersection(shapely.linestrings(lines), zone)).sum())


def _pairs(lines: list) -> list[LineString]:
    """Middle lines of long parallel pairs a wall apart, with nothing else to say they are one."""
    lines = [s for s in lines if math.dist(*s) >= 0.6]
    if len(lines) < 2:
        return []
    ends = np.array(lines, dtype=float)
    way = ends[:, 1] - ends[:, 0]
    long = np.hypot(*way.T)
    way /= long[:, None]
    tree = shapely.STRtree(shapely.linestrings(lines))
    boxes = shapely.buffer(shapely.linestrings(lines), _WALL[1], cap_style="flat")
    first, second = tree.query(boxes, predicate="intersects")
    keep = first < second
    first, second = first[keep], second[keep]
    first = first[straight := np.abs(
        way[first, 0] * way[second, 1] - way[first, 1] * way[second, 0]) < 0.01]
    second = second[straight]
    out = []
    for i, j in zip(first, second):
        side = np.array([-way[i][1], way[i][0]])
        apart = float((ends[j].mean(0) - ends[i][0]) @ side)
        if not _WALL[0] <= abs(apart) <= _WALL[1]:
            continue
        a, b = sorted((ends[j] - ends[i][0]) @ way[i])
        a, b = max(a, 0.0), min(b, float(long[i]))
        if b - a >= 0.6 and b - a >= 2 * abs(apart):
            start = ends[i][0] + side * apart / 2
            out.append(LineString([start + way[i] * a, start + way[i] * b]))
    return out


def check(items: list[Item], origin, k: float, solids: list, filled, openings, found,
          left: int) -> dict:
    """``left`` is how many door and window symbols found no wall. All shapes are in metres."""
    marks: dict[str, tuple[float, float]] = {}
    doubts: list[tuple[float, Point, str]] = []
    slab = shapely.union_all([s.polygon for s in solids if s.material == "floor"])
    walls = shapely.union_all([s.polygon for s in solids if s.material == "wall"])
    reach = filled.buffer(0.3)
    shapely.prepare(reach)

    marks["sizes"] = sum(s["off_mm"] is not None for s in found.sizes), len(found.sizes)
    for size in found.sizes:
        if size["off_mm"] is None and "at" in size:
            doubts.append((3, size["at"], f'the size "{size["text"]}" is not in the 3D'))

    names = [(t, at) for t, at in found.texts if len(t) <= 30 and _ROOM_WORDS.search(t)
             and not _OPEN.search(t) and not re.search(r"[:=]", t)
             and filled.envelope.contains(at)]
    whole = shapely.union_all([slab, *(p.shape for p in found.places)])
    lost = [(t, at) for t, at in names if not whole.contains(at)]
    marks["rooms"] = len(names) - len(lost), len(names)
    doubts += [(4, at, f'"{t}" has no floor under it') for t, at in lost]

    def real(p):
        return (p[0] - origin[0]) / k, (p[1] - origin[1]) / k

    drawn, like = [], []
    kinds: dict[str, list[float]] = {}
    for item in items:
        if item.kind == "text" or item.outline:
            continue
        lines = [(real(a), real(b)) for a, b in item.segments()] if item.kind == "poly" else []
        lines = [s for s in lines if math.dist(*s) >= 0.05]
        drawn += lines
        if item.dashed or item.layer in (DIMS, PATTERN, DOOR, WINDOW):
            continue
        inside = [s for s in lines if math.dist(*s) >= 0.3]
        total = kinds.setdefault(item.pen, [0.0, 0.0])
        total[item.layer == WALL] += sum(math.dist(*s) for s in inside)
        if item.layer != WALL:
            like += [(item.pen, s) for s in inside]
    faces = [(a, b) for part in cad._polygons(walls, 0) for ring in (part.exterior, *part.interiors)
             for a, b in zip(ring.coords, list(ring.coords)[1:]) if math.dist(a, b) >= 0.4]
    if faces and drawn:
        tree = shapely.STRtree(shapely.linestrings(drawn))
        total = good = 0.0
        # Above a door or window there is wall, but the plan shows the opening below it.
        holes = shapely.union_all(openings).buffer(0.02, join_style="mitre")
        shapely.prepare(holes)
        for face in faces:
            line = LineString(face)
            line = line.difference(holes) if holes.intersects(line) else line
            if line.length < 0.4:
                continue
            near = tree.geometries.take(tree.query(line, predicate="dwithin", distance=_NEAR))
            # Only lines that run along the face, not those that end on it.
            on = line.intersection(shapely.union_all(shapely.buffer(near, _NEAR))).length
            total += line.length
            good += line.length if on >= 0.9 * line.length else on
            if line.length - on >= 1.0:
                doubts.append((line.length - on, line.interpolate(0.5, normalized=True),
                               f"{line.length - on:.1f} m of wall face without a drawn line"))
        marks["lines"] = good, total
    # Lines drawn with the very pen of the walls that are still nowhere in the model.
    own = {pen for pen, (other, wall) in kinds.items() if wall >= 10 and wall >= 0.35 * other}
    pairs = [p for p in _pairs([s for pen, s in like if pen in own]) if reach.envelope.contains(p)]
    taken = shapely.union_all([filled, *openings, *(s.area for s in found.stairs),
                               *(p.shape.boundary.buffer(0.35) for p in found.places)]).buffer(0.05)
    built = sum(p.length / 2 for p in cad._polygons(walls, 0))  # near enough their length
    missed = 0.0
    seen = taken
    for pair in sorted(pairs, key=lambda p: -p.length):
        rest = pair.difference(seen).length
        if rest >= 0.6:
            missed += rest
            seen = seen.union(pair.buffer(0.3))
            doubts.append((rest, pair.interpolate(0.5, normalized=True),
                           f"{rest:.1f} m of double line drawn like a wall is not in the 3D"))
    marks["missed"] = built, built + missed
    marks["openings"] = len(openings), len(openings) + left

    checks, total, weight = [], 0.0, 0.0
    for name, (ok, of) in marks.items():
        if of:
            share = ok / of
            checks.append({"name": name, "ok": round(ok, 1), "of": round(of, 1),
                           "says": _SAYS[name]})
            total += _WEIGHT[name] * share
            weight += _WEIGHT[name]
    if not slab.area:  # walls that close nothing are no storey
        total *= 0.5
    doubts.sort(key=lambda d: -d[0])
    return {"score": round(100 * total / weight) if weight else 0, "checks": checks,
            "doubts": [{"at": [round(at.x, 2), round(at.y, 2)], "text": text,
                        "drawn": [at.x * k + origin[0], at.y * k + origin[1]]}
                       for _, at, text in doubts[:_MOST]]}
