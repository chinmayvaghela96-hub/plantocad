"""Beams and columns for a floor plan.

The covered area is cut again and again along a straight line from edge to edge, best along a wall,
until every piece is a rectangle that a slab can span. So every slab has a beam on all four sides,
and beams meet only at right angles. Columns stand where beams meet, and some are left out again
where they stand too close.
"""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import box

from ..model import DrawingError
from .design import Layout, Panel

CELL = 0.05  # m
MOST = 140  # columns in one frame: about a minute of work
SPAN = 5.0  # a slab is cut until no side is longer
LEAST = 1.2  # no strip of slab is cut thinner
CLOSE = 2.0  # columns nearer than this are thinned out
FAR = 5.6  # but no beam becomes longer
LIVE = {"stair": 3.0, "corridor": 3.0, "outside": 3.0}  # kN/sq m, IS 875-2 for homes, else 2.0
SUNK = 3.0  # kN/sq m of filling under a bath or a toilet
FLIGHT = 2.5  # the steps of a stair


class NoFrame(DrawingError):
    """This plan cannot be framed by straight beams."""


@dataclass
class _Map:
    inside: np.ndarray  # cells of covered floor, [x, y]
    wall: np.ndarray
    x: np.ndarray  # middle of each row of cells
    y: np.ndarray

    def __post_init__(self):
        def whole(a):
            out = np.zeros((a.shape[0] + 1, a.shape[1] + 1))
            out[1:, 1:] = a.cumsum(0).cumsum(1)
            return out
        self.area = whole(self.inside)
        near = self.wall.copy()
        near[1:] |= self.wall[:-1]
        near[:-1] |= self.wall[1:]
        self.along_y = np.pad((near & self.inside).cumsum(1), ((0, 0), (1, 0)))
        near = self.wall.copy()
        near[:, 1:] |= self.wall[:, :-1]
        near[:, :-1] |= self.wall[:, 1:]
        self.along_x = np.pad((near & self.inside).cumsum(0), ((1, 0), (0, 0)))

    def sum(self, a, b, c, d):
        s = self.area
        return s[b, d] - s[a, d] - s[b, c] + s[a, c]


def _map(body, filled) -> _Map:
    x0, y0, x1, y1 = body.bounds
    nx, ny = (max(1, round((b - a) / CELL)) for a, b in ((x0, x1), (y0, y1)))
    x, y = (lo + (np.arange(n) + 0.5) * CELL for lo, n in ((x0, nx), (y0, ny)))
    gx, gy = np.meshgrid(x, y, indexing="ij")
    shapely.prepare([body, filled])
    return _Map(shapely.contains_xy(body, gx, gy), shapely.contains_xy(filled, gx, gy), x, y)


def _cut(m: _Map, a, b, c, d, used: tuple):
    """The best line through a piece of the map: (score, axis, cell)."""
    size = (b - a) * (d - c)
    whole = m.sum(a, b, c, d)
    mixed = min(whole, size - whole)
    best = None
    thin = round(LEAST / CELL)
    for axis, lo, hi, side in ((0, a, b, d - c), (1, c, d, b - a)):
        at = np.arange(lo + 1, hi)
        if not len(at):
            continue
        if axis == 0:
            left = m.sum(a, at, c, d)
            walls = m.along_y[at, d] - m.along_y[at, c]
            floor = m.area[at + 1, d] - m.area[at, d] - m.area[at + 1, c] + m.area[at, c]
        else:
            left = m.area[b, at] - m.area[a, at] - m.area[b, c] + m.area[a, c]
            walls = m.along_x[b, at] - m.along_x[a, at]
            floor = m.area[b, at + 1] - m.area[a, at + 1] - m.area[b, at] + m.area[a, at]
        one, two = (at - lo) * side, (hi - at) * side
        gain = (mixed - np.minimum(left, one - left)
                - np.minimum(whole - left, two - whole + left)) / size
        part = np.minimum(at - lo, hi - at)
        on = walls / np.maximum(floor, 1)
        score = 4 * gain + on + 0.4 * part / (hi - lo)
        for u in used[axis]:
            score[np.abs(at - u) <= 1] += 0.35
            score[(np.abs(at - u) > 1) & (np.abs(at - u) * CELL < 0.45)] -= 0.5
        score[(part < thin) & (gain < 0.04)] = -9
        score[part < 0.5 / CELL] = -9
        n = int(np.argmax(score))
        # The middle of a wall, not its first row of cells.
        first = last = n
        while first > 0 and score[first - 1] > score[n] - 0.06:
            first -= 1
        while last < len(at) - 1 and score[last + 1] > score[n] - 0.06:
            last += 1
        if last - first < 0.5 / CELL:
            n = (first + last) // 2
        if score[n] > -5 and (best is None or score[n] > best[0]):
            best = float(score[n]), axis, int(at[n])
    return best


def _pieces(m: _Map, span: float) -> list:
    """Rectangles of cells that together are the covered floor."""
    out, used, todo = [], (set(), set()), [(0, m.inside.shape[0], 0, m.inside.shape[1])]
    while todo:
        a, b, c, d = todo.pop(0)
        size = (b - a) * (d - c)
        whole = m.sum(a, b, c, d)
        if whole * CELL**2 < 0.8 or whole < 0.1 * size:
            continue
        mixed = min(whole, size - whole)
        if mixed * CELL**2 < max(0.8, 0.04 * size * CELL**2) and max(b - a, d - c) * CELL <= span:
            if whole > size / 2:
                out.append((a, b, c, d))
            continue
        cut = _cut(m, a, b, c, d, used)
        if cut is None:
            if whole > size / 2:
                out.append((a, b, c, d))
            continue
        _, axis, at = cut
        near = [u for u in used[axis] if abs(u - at) * CELL < 0.3]
        if near:
            at = min(near, key=lambda u: abs(u - at))
            lo, hi = (a, b) if axis == 0 else (c, d)
            if not lo < at < hi:
                at = cut[2]
        used[axis].add(at)
        todo += [(a, at, c, d), (at, b, c, d)] if axis == 0 else [(a, b, c, at), (a, b, at, d)]
        if len(out) + len(todo) > 400:
            raise NoFrame("This floor is too large for one frame. Give one building at a time.")
    return out


def _net(rects: list) -> tuple:
    """Joints and beams along the sides of the rectangles."""
    spots = sorted({(x, y) for x0, y0, x1, y1 in rects for x in (x0, x1) for y in (y0, y1)})
    at = {p: n for n, p in enumerate(spots)}
    beams = set()
    for x0, y0, x1, y1 in rects:
        for axis, lo, hi, line in ((0, x0, x1, y0), (0, x0, x1, y1), (1, y0, y1, x0),
                                   (1, y0, y1, x1)):
            row = sorted(p for p in spots
                         if p[1 - axis] == line and lo <= p[axis] <= hi)
            beams |= {(at[p], at[q]) for p, q in zip(row, row[1:])}
    return np.array(spots, float), sorted(beams)


def _thin(joints: np.ndarray, beams: list) -> list:
    """Leave columns out where they stand close, as long as a straight beam passes there that
    does not become too long."""
    n = len(joints)
    stands = [True] * n

    def run(j, axis, way):
        """Length of the straight beam from a joint to the next column, and that column."""
        here, long = j, 0.0
        while True:
            there = next((k for k in near[here] if (joints[k][axis] - joints[here][axis]) * way
                          > 0.01 and abs(joints[k][1 - axis] - joints[here][1 - axis]) < 0.01),
                         None)
            if there is None:
                return None
            long += abs(joints[there][axis] - joints[here][axis])
            if stands[there]:
                return long, there
            here = there

    near = [[] for _ in range(n)]
    for a, b in beams:
        near[a].append(b)
        near[b].append(a)
    while True:
        worst = None
        for j in range(n):
            if not stands[j]:
                continue
            runs = {(axis, way): run(j, axis, way) for axis in (0, 1) for way in (1, -1)}
            close = min((r[0] for r in runs.values() if r), default=99)
            if close >= CLOSE:
                continue
            through = [r[0] + s[0] for axis in (0, 1)
                       if (r := runs[axis, 1]) and (s := runs[axis, -1])]
            if not through or max(through) > FAR:
                continue
            # A joint where four beams meet stays before one where three do.
            rank = sum(r is not None for r in runs.values()), close, max(through)
            if worst is None or rank < worst[0]:
                worst = rank, j
        if worst is None:
            return [j for j in range(n) if stands[j]]
        stands[worst[1]] = False


def _apart(rects: list) -> list:
    """The rectangles of each building, the largest building first."""
    shapes = [box(*r) for r in rects]
    tree = shapely.STRtree(shapes)
    own = list(range(len(rects)))

    def top(n):
        while own[n] != n:
            n = own[n]
        return n

    for n, b in enumerate(shapes):
        for k in tree.query(b):
            if k > n and b.intersection(shapes[k]).length > 0.3:
                own[top(int(k))] = top(n)
    groups = {}
    for n, r in enumerate(rects):
        groups.setdefault(top(n), []).append(r)
    return sorted(groups.values(), key=lambda g: -sum((c - a) * (d - b) for a, b, c, d in g))


def of_plan(plan, high: float = 3.0, span: float = SPAN, which: int = 0) -> Layout:
    """Beams along the walls of a plan as ``site.rooms`` reads it, with what they carry.

    A sheet may show several buildings or floors. ``which`` counts them from the largest.
    """
    rooms = [r for r in plan.rooms if r.kind != "shaft"]
    if not rooms:
        raise NoFrame("No closed rooms were found on this plan. Look at the walls first.")
    hung = [r for r in rooms if r.kind == "outside"
            and 2 * shapely.maximum_inscribed_circle(r.shape, tolerance=0.02).length < 1.8]
    inner = [r.shape for r in rooms if not any(r is h for h in hung)]
    near = shapely.union_all(inner).buffer(0.45, join_style="mitre")
    body = shapely.union_all([plan.filled.intersection(near), *inner])
    body = body.buffer(0.15, join_style="mitre").buffer(-0.15, join_style="mitre")
    parts = [p for p in shapely.get_parts(body) if p.area > 6]
    if not parts:
        raise NoFrame("No building was found on this plan.")
    body = shapely.union_all(parts)
    half = 0.1  # beams lie in the middle of the outer walls
    body = body.buffer(-half, join_style="mitre")
    m = _map(body, plan.filled)
    found = _pieces(m, span)
    if not found:
        raise NoFrame("No building was found on this plan.")
    x0, y0 = body.bounds[:2]
    rects = [tuple(round(v, 3) for v in (x0 + a * CELL, y0 + c * CELL, x0 + b * CELL,
                                         y0 + d * CELL)) for a, b, c, d in found]
    every = [g for g in _apart(rects) if sum((c - a) * (d - b) for a, b, c, d in g) > 12]
    if not every:
        raise NoFrame("No building was found on this plan.")
    if not 0 <= which < len(every):
        raise NoFrame(f"This sheet shows {len(every)} buildings or floors.")
    rects = every[which]
    joints, beams = _net(rects)
    tree = shapely.STRtree([r.shape for r in rooms])
    panels = []
    for r in rects:
        b = box(*r)
        live, more = 0.0, 0.0
        for k in tree.query(b):
            share = rooms[k].shape.intersection(b).area / b.area
            kind = rooms[k].kind
            live += share * (LIVE.get(kind, 2.0) - 2.0)
            more += share * (SUNK if kind in ("bath", "toilet", "wash") else
                             FLIGHT if kind == "stair" else 0.0)
        inside = b.buffer(-0.2, join_style="mitre")
        wall = plan.filled.intersection(inside).area / b.area if not inside.is_empty else 0.0
        more += wall * high * (20 + 0.6 / 0.115)
        panels.append(Panel(*r, round(2.0 + live, 2), round(more, 2)))
    walls = []
    for a, b in beams:
        strip = shapely.LineString([joints[a], joints[b]])
        thick = plan.filled.intersection(strip.buffer(0.2, cap_style="flat")).area / strip.length
        walls.append(round(min(thick, 0.35), 3) if thick > 0.02 else 0.0)
    out = Layout(joints, beams, walls, panels, _thin(joints, beams))
    out.others = len(every) - 1
    lines = [shapely.LineString([joints[a], joints[b]]) for a, b in beams]
    whole = shapely.union_all([box(*r) for r in rects])
    hung = [r for r in hung if r.shape.distance(whole) < 0.5]
    for r in hung:
        reach = r.shape.buffer(0.35, join_style="mitre")
        held = [(line.intersection(reach).length, n) for n, line in enumerate(lines)
                if out.edge[n]]
        long = sum(v for v, _ in held if v > 0.5)
        if not long:
            out.loose.append(r.name or "balcony")
            continue
        deep = r.shape.area / max(v for v, _ in held)
        for v, n in held:
            if v > 0.5:
                out.hung[n] = out.hung[n] + r.shape.area * v / long / lines[n].length
        out.reach = max(out.reach, deep)
    return out


def ok(layout: Layout) -> str:
    """Why a layout cannot stand, '' if it can."""
    if len(layout.columns) < 4:
        return "Fewer than four columns."
    joined = {n: set() for n in range(len(layout.joints))}
    for a, b in layout.beams:
        joined[a].add(b)
        joined[b].add(a)
    seen, todo = set(), [layout.columns[0]]
    while todo:
        j = todo.pop()
        if j not in seen:
            seen.add(j)
            todo += joined[j]
    return "" if len(seen) == len(layout.joints) else "The building has parts that do not touch."


__all__ = ["NoFrame", "of_plan", "ok"]
