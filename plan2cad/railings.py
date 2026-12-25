"""Solids for stairs and railings, from what ``fittings`` found on the plan."""

import math

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge

from . import cad_export as cad
from . import safe
from .fittings import STRIP, Stair

THICK = 0.15  # stair slab under the steps
PARAPET = 0.12  # two lines this far apart or more are a low wall, closer ones a railing
STAIR_RAIL = 0.9  # above the front edge of the steps


def _strip(a, b, width: float, side: float = 0.0) -> Polygon:
    """A band along a-b: around it, or with side 1 and -1 all to its left or right."""
    a, b = np.array(a, float), np.array(b, float)
    way = (b - a) / np.linalg.norm(b - a)
    left = np.array((-way[1], way[0])) * width
    low, high = (side - 1) / 2 * left, (side + 1) / 2 * left
    return Polygon([a + low, b + low, b + high, a + high])


def _spots(length: float, most: float) -> np.ndarray:
    return np.linspace(0.03, length - 0.03, max(2, math.ceil(length / most) + 1))


def steps(stair: Stair, rise: float) -> list:
    """Every step and landing, with the first riser on 0."""
    out, done = [], 0
    for n, flight in enumerate(stair.flights):
        for shape in flight.steps():
            done += 1
            top = done * rise
            out.append(cad._Solid(f"Step {done}", "stair", shape,
                                  max(0.0, top - rise - THICK), top))
        done += 1
        if n < len(stair.landings):
            out.append(cad._Solid(f"Landing {n + 1}", "stair", stair.landings[n],
                                  max(0.0, done * rise - THICK), done * rise))
    return out


def _sides(flight) -> list[tuple]:
    """(from, to, risers between, risers before, a point inside) of its two edges.

    A straight flight has one stretch on either side. Where it turns, every step has its own,
    and two round a corner of the wall.
    """
    out = []
    if not flight.treads:
        middle = np.array(flight.area.centroid.coords[0])
        for side in (0, 1):
            a, b = (np.array(flight.lines[i][side]) for i in (0, -1))
            out.append((a, b, len(flight.lines) - 1, 0, middle))
        return out
    for side in (0, 1):
        runs: list[list] = []
        for n, (low, high) in enumerate(zip(flight.lines, flight.lines[1:])):
            a, b = np.array(low[side]), np.array(high[side])
            points = [a, b]
            chord = LineString([a, b]) if math.dist(a, b) > 0.02 else None
            if chord is None:
                continue
            inside = np.array(flight.treads[n].centroid.coords[0])
            other = LineString([low[1 - side], high[1 - side]])
            away = [np.array(p) for p in flight.treads[n].exterior.coords
                    if chord.distance(shapely.Point(p)) > 0.04
                    and other.distance(shapely.Point(p)) > 0.5 * flight.width]
            if away:
                points.insert(1, max(away, key=lambda p: chord.distance(shapely.Point(p))))
            total = sum(math.dist(p, q) for p, q in zip(points, points[1:]))
            at = float(n)
            for p, q in zip(points, points[1:]):
                part = math.dist(p, q) / total
                if part * total > 0.02:
                    runs.append([p, q, part, at, inside])
                at += part
        joined: list[list] = []
        for p, q, part, at, inside in runs:
            if joined:
                last = joined[-1]
                one, two = (last[1] - last[0]) / last[2], (q - p) / part
                if math.dist(last[1], p) < 0.02 and np.linalg.norm(one - two) < 0.02:
                    last[1], last[2] = q, last[2] + part
                    continue
            joined.append([p, q, part, at, inside])
        out += [tuple(run) for run in joined]
    return out


def beside_stairs(stair: Stair, rise: float, walls) -> list:
    """Handrails where no wall stands beside the steps."""
    out, done, near = [], 0, walls.buffer(0.12)
    joints = shapely.union_all([LineString(f.lines[i]) for f in stair.flights for i in (0, -1)])
    for n, flight in enumerate(stair.flights):
        count = len(flight.lines)
        for a, b, risers, before, middle in _sides(flight):
            run = float(np.linalg.norm(b - a))
            way = (b - a) / run
            grade = rise * risers / run
            open_ = LineString([a, b]).difference(near)
            for part in shapely.get_parts(open_):
                if part.length < (0.12 if flight.treads else 0.4):
                    continue
                p, q = sorted(map(np.array, part.coords), key=lambda r: float((r - a) @ way))
                turn = way[0] * (middle - a)[1] - way[1] * (middle - a)[0]
                inward = np.array((-way[1], way[0])) * (0.04 if turn > 0 else -0.04)
                p, q = p + inward, q + inward
                level = rise * (done + 1 + before) + grade * float((p - inward - a) @ way)
                tilt = (*p, *(grade * way))
                for height, thick in ((STAIR_RAIL, 0.05), (0.6, 0.02), (0.3, 0.02)):
                    out.append(cad._Solid("Handrail", "rail", _strip(p, q, thick),
                                          level + height - thick, level + height, tilt=tilt))
                long = float(np.linalg.norm(q - p))
                for t in _spots(long, 1.0):
                    spot = p + way * t
                    foot = level + grade * t
                    out.append(cad._Solid(
                        "Post", "rail", _strip(spot - way * 0.02, spot + way * 0.02, 0.04),
                        max(0.0, foot - rise), foot + STAIR_RAIL - 0.05))
        done += count
        if n < len(stair.landings):
            floor = stair.landings[n]
            edge = floor.exterior.difference(shapely.union_all([near, joints.buffer(0.05)]))
            made, _ = around(edge, floor, [], walls, STAIR_RAIL)
            for solid in made:
                solid.bottom, solid.top = solid.bottom + done * rise, solid.top + done * rise
            out += made
    return out


def around(edge, slab, drawn: list, walls, height: float, roofs=None) -> tuple[list, float]:
    """Railings along the open edges of a slab whose top is 0, and their length.

    The plan shows how thick they are: two lines close together are a railing, a wide band
    is a low wall. With nothing drawn it is a railing of 5 cm, but none on plain ``roofs``.
    """
    merged = linemerge(edge) if edge.geom_type == "MultiLineString" else edge
    out, low_walls, total = [], [], 0.0
    lines = [(np.array(a), np.array(b)) for a, b in drawn]
    inside = slab.buffer(1e-6)
    for part in shapely.get_parts(merged):
        points = list(part.simplify(0.005).coords) if part.geom_type == "LineString" else []
        for a, b in zip(points, points[1:]):
            long = math.dist(a, b)
            if long < 0.25:
                continue
            side = 1.0 if inside.contains(_strip(a, b, 0.02, 1.0).centroid) else -1.0
            width = _drawn_width(np.array(a), np.array(b), side, lines)
            if not width and roofs and roofs.contains(_strip(a, b, 0.1, side).centroid):
                continue
            width = width or 0.05
            total += long
            if width >= PARAPET:
                low_walls.append(_strip(a, b, width, side))
                continue
            way = (np.array(b) - a) / long
            middle = np.array((-way[1], way[0])) * side * width / 2
            p, q = np.array(a) + middle, np.array(b) + middle
            for top, thick in ((height, 0.05), (0.7 * height, 0.02), (0.4 * height, 0.02),
                               (0.12, 0.02)):
                out.append(cad._Solid("Railing", "rail", _strip(p, q, min(thick, width)),
                                      top - thick, top))
            for t in _spots(long, 1.2):
                spot = p + way * t
                out.append(cad._Solid(
                    "Post", "rail", _strip(spot - way * 0.02, spot + way * 0.02, min(0.04, width)),
                    0.0, height - 0.05))
    if low_walls:
        shape = safe.union_all(low_walls, grid_size=0.001).intersection(slab).difference(walls)
        out += [cad._Solid("Parapet", "wall", p, 0.0, height)
                for p in cad._polygons(cad._tidy(shape), 0.01)]
    return out, total


def _drawn_width(a, b, side: float, lines: list) -> float | None:
    long = float(np.linalg.norm(b - a))
    way = (b - a) / long
    inward = np.array((-way[1], way[0])) * side
    best = None
    for p, q in lines:
        away = float((p - a) @ inward), float((q - a) @ inward)
        if abs(away[0] - away[1]) > 0.01 or not 0.03 <= away[0] <= STRIP:
            continue
        along = sorted((float((p - a) @ way), float((q - a) @ way)))
        if min(along[1], long) - max(along[0], 0) >= 0.7 * long and (
            best is None or away[0] < best
        ):
            best = away[0]
    return best
