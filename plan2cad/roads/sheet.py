"""Road sheets plotted from CAD: the painted road surface, and views that show one road in pieces.

Coordinates are points on the paper until the caller scales them.
"""

import re
from collections import defaultdict

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box

SURFACE = re.compile(r"road|carriage|asphalt|bitum|black.?top", re.I)
_NOT_SURFACE = re.compile(
    r"mark|line|divider|median|kerb|curb|foot|cycle|pav(er|ing)|edge|dirt|kac+ha|text|name", re.I)
_LEAST = 200  # lines in a view that is worth joining to others


def frames(clips: dict, size: tuple[float, float]) -> list[tuple]:
    """The view windows on a sheet that lie beside each other."""
    page = size[0] * size[1]
    found = [c for c, n in clips.items() if c and n >= _LEAST
             and 0.02 * page < (c[2] - c[0]) * (c[3] - c[1]) < 0.95 * page]
    found.sort(key=lambda c: -(c[2] - c[0]) * (c[3] - c[1]))
    out: list[tuple] = []
    for c in found:
        if all(box(*c).intersection(box(*o)).area < 0.02 * box(*c).area for o in out):
            out.append(c)
    return out


def _signs(items) -> dict:
    """Things that look the same in two views, by layer, shape and size; each only once."""
    seen = defaultdict(list)
    for item in items:
        pts = np.array(item.pts if item.pts else item.outline_points())
        low, high = pts.min(axis=0), pts.max(axis=0)
        wide = (high - low).round(1)
        if item.kind != "text" and (len(pts) < 3 or wide.max() < 0.8):
            continue
        seen[item.src, item.kind, item.text, item.fill, len(pts), *wide.tolist()].append(low)
    return {k: v[0] for k, v in seen.items() if len(v) == 1}


def _shift(one: dict, two: dict) -> np.ndarray | None:
    """How far view ``two`` must move to continue view ``one``."""
    both = one.keys() & two.keys()
    if len(both) < 12:
        return None
    moves = np.array([one[k] - two[k] for k in both])
    near = shapely.STRtree(shapely.points(moves))
    a, _ = near.query(shapely.points(moves), predicate="dwithin", distance=0.15)
    votes = np.bincount(a, minlength=len(moves))
    best = int(votes.argmax())
    if votes[best] < max(12, 0.3 * len(moves)):
        return None
    return np.median(moves[np.hypot(*(moves - moves[best]).T) <= 0.15], axis=0)


def places(items: list, views: list[tuple]) -> list[tuple[tuple, np.ndarray]]:
    """The views that show one place, each with the move that joins it to the first."""
    if not views:
        return []
    inside: list[list] = [[] for _ in views]
    for item in items:
        pts = np.array(item.pts if item.pts else item.outline_points())
        x, y = pts.mean(axis=0)
        for n, (x0, y0, x1, y1) in enumerate(views):
            if x0 <= x <= x1 and y0 <= y <= y1:
                inside[n].append(item)
                break
    signs = [_signs(v) for v in inside]
    todo, groups = set(range(len(views))), []
    while todo:
        first = min(todo)
        todo.discard(first)
        group, queue = {first: np.zeros(2)}, [first]
        while queue:
            n = queue.pop()
            for m in sorted(todo):
                move = _shift(signs[n], signs[m])
                if move is not None:
                    group[m] = group[n] + move
                    todo.discard(m)
                    queue.append(m)
        groups.append(group)
    best = max(groups, key=lambda g: sum(len(inside[n]) for n in g))
    return [(views[n], best[n]) for n in sorted(best)]


class Joined:
    """Several views of one place as one drawing. What two views show is kept once."""

    def __init__(self, parts: list[tuple[tuple, np.ndarray]]) -> None:
        self.parts, covered = [], Polygon()
        for view, move in parts:
            window = box(*view)
            here = box(view[0] + move[0], view[1] + move[1], view[2] + move[0], view[3] + move[1])
            fresh = here.difference(covered)
            covered = covered.union(here)
            shapely.prepare(window)
            shapely.prepare(fresh)
            self.parts.append((window, move, fresh))
        self.whole = covered

    def lines(self, lines: list[np.ndarray]) -> list[np.ndarray]:
        out = []
        for window, move, fresh in self.parts:
            made = np.array([LineString(p) for p in lines])
            for g in made[shapely.intersects(window, made)]:
                g = LineString(shapely.get_coordinates(g) + move)
                if not fresh.covers(g):
                    g = g.intersection(fresh)
                out += [shapely.get_coordinates(p) for p in shapely.get_parts(g)
                        if p.geom_type == "LineString" and p.length > 0]
        return out

    def area(self, shapes: list[Polygon]) -> Polygon:
        made = np.array(shapes)
        return shapely.union_all([
            shapely.transform(shapely.union_all(shapely.intersection(
                made[shapely.intersects(window, made)], window)), lambda c, move=move: c + move)
            for window, move, _ in self.parts])


def surface(items: list, unit: float, marks: re.Pattern) -> list[Polygon]:
    """The shapes the road is painted with, when a layer says so. Marking on it counts as road."""
    found, paint = defaultdict(list), []
    for item in items:
        if not item.filled or item.kind != "poly" or len(item.pts) < 3:
            continue
        shape = shapely.make_valid(Polygon(item.pts))
        if marks.search(item.src):
            paint.append(shape)
        elif not item.fill.endswith("hole") and SURFACE.search(item.src) and not (
                _NOT_SURFACE.search(item.src)):
            found[item.src].append(shape)
    best: list = []
    for shapes in found.values():
        whole = shapely.union_all(shapes)
        area = whole.area * unit ** 2
        wide = 2 * whole.area / max(whole.length, 1e-9) * unit
        if area > 400 and wide > 2 and area > sum(s.area for s in best) * unit ** 2:
            best = shapes
    if not best:
        return []
    road = np.array(paint)[shapely.STRtree(paint).query(
        shapely.union_all(best), predicate="intersects")] if paint else []
    return [*best, *road]


def clean(road, unit: float, whole=None):
    """The road in metres without the seams and small holes of the plot, and where the sheet
    cuts it off."""
    road = shapely.transform(road, lambda c: c * unit)
    road = road.buffer(0.03, join_style="mitre").buffer(-0.06, join_style="mitre").buffer(
        0.03, join_style="mitre")
    parts = []
    for p in shapely.get_parts(road):
        if p.geom_type == "Polygon" and p.area > 25:
            parts.append(Polygon(p.exterior, [r for r in p.interiors if Polygon(r).area > 4]))
    road = shapely.union_all(parts).simplify(0.01)
    if whole is None or road.is_empty:
        return road, []
    rim = shapely.transform(whole, lambda c: c * unit).boundary.buffer(0.12)
    cut = shapely.line_merge(shapely.union_all(
        [s for s in shapely.get_parts(shapely.union_all([road.boundary]).intersection(rim))
         if s.geom_type == "LineString" and s.length > 0.5]))
    return road, [g for g in shapely.get_parts(cut) if g.length > 1]

