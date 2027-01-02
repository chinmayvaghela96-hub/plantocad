"""Stairs that turn: winders between or at the end of straight flights, and spiral stairs.

A winder is a step drawn by lines that fan out from the inner corner of the turn. Every line is
one riser, as on a straight flight, so a turning stair is one flight whose lines turn.
"""

import math

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon

from . import safe

HUB = 0.32  # the lines of winders end this near to the corner that they turn round
_LEAST, _MOST = 7.0, 50.0  # degrees between two lines
_AT = 0.05


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    return v / max(float(np.linalg.norm(v)), 1e-9)


def _fan(near: list, hub, out, ahead, whole: float, width: float) -> list[tuple[float, tuple]]:
    """(angle, (inner end, outer end)) of the lines that turn from ``out`` over ``ahead``."""
    found = []
    core = LineString(hub) if math.dist(*hub) > 0.01 else Point(hub[0])
    middle = np.mean(hub, axis=0)
    for p, q in near:
        inner, outer = sorted((p, q), key=lambda e: math.dist(e, middle))
        if core.distance(Point(inner)) > HUB or math.dist(inner, outer) < 0.55 * width:
            continue
        way = _unit(np.subtract(outer, inner))
        angle = math.degrees(math.atan2(float(way @ ahead), float(way @ out)))
        if angle < -90:
            angle += 360
        # It points away from the corner: seen along the line, the corner lies on it.
        off = LineString([np.subtract(inner, way * 1.0), inner]).distance(core)
        if _LEAST <= angle <= whole - _LEAST and off <= 0.06:
            found.append((angle, (tuple(inner), tuple(outer))))
    # Between two newel posts the lines run side by side: there the place along them counts.
    along = _unit(np.subtract(hub[1], hub[0]))
    apart = math.dist(*hub) > 0.15

    def place(line) -> float:
        return float(np.subtract(line[0], hub[0]) @ along) if apart else 0.0

    found.sort(key=lambda f: (round(f[0] / 3), place(f[1])))
    out_: list = []
    for angle, line in found:
        if out_ and angle - out_[-1][0] < 3 and place(line) - place(out_[-1][1]) < 0.12:
            # Drawn twice, or with the nosing.
            if math.dist(*line) > math.dist(*out_[-1][1]):
                out_[-1] = (angle, line)
            continue
        out_.append((angle, line))
    gaps = np.diff([0.0, *(a for a, _ in out_), whole])
    beside = [place(b[1]) - place(a[1]) >= 0.12 for a, b in zip(out_, out_[1:])]
    fine = [g >= _LEAST or ok for g, ok in zip(gaps, [False, *beside, False])]
    if len(out_) == 2 and whole == 180:  # two corner lines, and a wide step between them
        return out_ if max(gaps[0], gaps[2]) <= _MOST and gaps[1] <= 100 and all(fine) else []
    return out_ if out_ and all(fine) and gaps.max() <= _MOST else []


def _treads(rows: list, shape, corner_cut: bool) -> list[Polygon]:
    """The step between every two of the lines (inner end, outer end)."""
    out = []
    for (a, b), (c, d) in zip(rows, rows[1:]):
        if corner_cut:
            far = [np.add(a, np.subtract(b, a) * 4), np.add(c, np.subtract(d, c) * 4)]
            wedge = shapely.make_valid(Polygon([a, far[0], far[1], c]))
            parts = [p for p in shapely.get_parts(safe.intersection(wedge, shape, 0.0005))
                     if isinstance(p, Polygon)] if not wedge.is_empty else []
            out.append(max(parts, key=lambda p: p.area) if parts else Polygon())
        else:
            out.append(Polygon([a, b, d, c]))
    return out


def turn(flight, following, near: list, solid):
    """The lines and steps of the turn after ``flight``: (lines, steps, inner side) or None.

    ``following`` is the next straight flight. Without it the winders end the stair, and the
    last line is where they reach the floor.
    """
    last, ahead = flight.lines[-1], flight.leaves
    best = None
    for side in (0, 1):
        hub, tip = np.array(last[side]), np.array(last[1 - side])
        out, width = _unit(tip - hub), math.dist(hub, tip)
        if following is not None:
            first = following.lines[0]
            inner, outer = sorted(first, key=lambda e: math.dist(e, hub))
            if math.dist(hub, inner) > 1.0:
                continue
            cosine = float(ahead @ following.enters)
            if abs(cosine) > 0.3 and cosine > -0.9:
                continue
            if abs(cosine) <= 0.3 and float(following.enters @ out) > 0:
                continue  # it turns away from this side
            whole = 180.0 if cosine < -0.9 else 90.0
        else:
            inner, outer, whole = tuple(hub), None, 90.0
        fan = _fan(near, (tuple(hub), tuple(inner)), out, ahead, whole, width)
        if len(fan) < (1 if following is not None else 2):
            continue
        rows = [line for _, line in fan]
        ends = np.array([line[1] for line in rows])
        reach = float(max((ends - hub) @ ahead))
        if outer is not None:
            reach = max(reach, float((np.array(outer) - hub) @ ahead))
        else:
            outer = tuple(hub + ahead * reach)
        if not 0.6 * width <= reach <= 1.7 * width:
            continue
        # In the frame of the flight: x is ahead, y is out from the corner.
        flat = np.array([[(np.array(p) - hub) @ ahead, (np.array(p) - hub) @ out]
                         for p in (hub, tip, inner, outer)])
        x0, y0, x1, y1 = 0.0, flat[:, 1].min(), reach, max(flat[:, 1].max(), 0.0)
        if whole == 180:  # over both flights
            y0 = min(y0, flat[3, 1])
        frame = [hub + ahead * x + out * y for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        shape = Polygon(frame)
        edge = shape.exterior
        square = all(edge.distance(Point(e)) <= _AT for e in ends)
        radii = [math.dist(e, np.mean((hub, inner), axis=0)) for e in ends]
        rounded = max(radii) - min(radii) <= 0.06
        if len(fan) == 1:
            corner = min(math.dist(ends[0], c) for c in frame)
            if not square or corner > _AT or math.dist(rows[0][0], hub) > 0.12:
                continue  # one line says two steps only from corner to corner
        elif not square and not rounded:
            continue
        open_ = safe.difference(shape, solid, 0.0005)
        if square and open_.area < 0.8 * shape.area:
            continue
        steps = _treads([(tuple(hub), tuple(tip)), *rows, (tuple(inner), tuple(outer))],
                        open_, square)
        total = sum(s.area for s in steps)
        if any(not s.is_valid or s.area < 0.03 for s in steps):
            continue
        if square and total < 0.85 * open_.area or not square and solid.intersection(
                shapely.union_all(steps)).area > 0.15 * total:
            continue
        lines = [line if side == 0 else line[::-1] for line in rows]
        if following is None:
            exit_ = (tuple(inner), tuple(outer))
            lines.append(exit_ if side == 0 else exit_[::-1])
        if best is None or len(lines) > len(best[0]):
            best = lines, steps, side
    return best


def after(line, way, tread: float, near: list) -> list:
    """Straight steps that go on from ``line``: a few, too short for a flight of their own."""
    out, last = [], line
    while len(out) < 12:
        aim = [np.add(p, way * tread) for p in last]
        fit = [(p, q) if math.dist(p, aim[0]) < math.dist(q, aim[0]) else (q, p) for p, q in near]
        fit = [(p, q) for p, q in fit
               if math.dist(p, aim[0]) <= 0.06 and math.dist(q, aim[1]) <= 0.06
               and abs(float(_unit(np.subtract(q, p)) @ way)) <= 0.02]
        if not fit:
            return out
        last = min(fit, key=lambda f: math.dist(f[0], aim[0]) + math.dist(f[1], aim[1]))
        out.append(last)
    return out


def spirals(lines: list, solid) -> list[tuple[list, list[Polygon]]]:
    """(lines, steps) of stairs that turn round one point, from one end to the other."""
    rows = [(p, q) for p, q in lines if 0.5 <= math.dist(p, q) <= 2.2]
    if len(rows) < 8:
        return []
    data = np.array(rows)
    mid, way = data.mean(axis=1), data[:, 1] - data[:, 0]
    long = np.linalg.norm(way, axis=1)
    way = way / long[:, None]
    tree = shapely.STRtree(shapely.points(mid))
    used, out = np.zeros(len(rows), dtype=bool), []
    for i in range(len(rows)):
        if used[i]:
            continue
        for j in tree.query(Point(mid[i]).buffer(1.0)):
            cross = float(way[i][0] * way[j][1] - way[i][1] * way[j][0])
            if j <= i or used[j] or not 0.15 <= abs(cross) <= 0.77 or abs(long[i] - long[j]) > 0.03:
                continue
            gap = mid[j] - mid[i]
            hub = mid[i] + way[i] * (gap[0] * way[j][1] - gap[1] * way[j][0]) / cross
            size = math.dist(hub, mid[i])
            low = size - long[i] / 2
            if abs(size - math.dist(hub, mid[j])) > 0.02 or not -0.02 <= low <= 0.6 or size > 1.7:
                continue
            around = tree.query(Point(hub).buffer(size + 0.03))
            off = mid[around] - hub
            radius = np.linalg.norm(off, axis=1)
            lies = np.abs(off[:, 0] * way[around, 1] - off[:, 1] * way[around, 0]) <= 0.02
            ring = around[lies & (np.abs(radius - size) <= 0.02)
                          & (np.abs(long[around] - long[i]) <= 0.03)]
            turns: list[tuple[float, int]] = []
            for angle, n in sorted((math.degrees(math.atan2(*(mid[n] - hub)[::-1])) % 360, int(n))
                                   for n in ring):
                if not turns or angle - turns[-1][0] > 2:
                    turns.append((angle, n))
            if len(turns) < 8:
                continue
            angles = np.array([a for a, _ in turns])
            gaps = np.diff(np.r_[angles, angles[0] + 360])
            step = float(np.median(gaps))
            if not 10 <= step <= 45 or sum(abs(gaps - step) > 1.5) > 1:
                continue
            first = (int(np.argmax(gaps)) + 1) % len(turns)
            order = [turns[(first + n) % len(turns)][1] for n in range(len(turns))]
            made = [tuple(tuple(e) for e in sorted(data[n].tolist(),
                                                   key=lambda e: math.dist(e, hub)))
                    for n in order]
            steps = [Polygon([a, b, d, c]) if math.dist(a, c) > 0.005 else Polygon([a, b, d])
                     for (a, b), (c, d) in zip(made, made[1:])]
            whole = shapely.union_all(steps)
            if solid.intersection(whole).area > 0.1 * whole.area:
                continue
            used[order] = True
            out.append((made, steps))
            break
    return out


def shift(steps: list | None, dx: float, dy: float) -> list | None:
    return steps and [affinity.translate(s, dx, dy) for s in steps]


