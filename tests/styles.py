"""Different drafting habits applied to the same plan, to test beyond one tidy style."""

import math

from shapely.geometry import LineString
from shapely.ops import polygonize, unary_union

from tests.plans import Truth


def _copy(truth, items):
    return Truth(items=items, doors=truth.doors, windows=truth.windows, size=truth.size)


def open_ends(truth):
    """Wall faces only: no lines closing the wall at doors and windows."""
    keep = []
    for layer, kind, data in truth.items:
        if layer == "A-WALL" and 100 <= math.dist(*data[0]) <= 235:
            w, h = truth.size
            on_edge = all(x in (0, w) for x, _ in data[0]) or all(y in (0, h) for _, y in data[0])
            if not on_edge:
                continue
        keep.append((layer, kind, data))
    return _copy(truth, keep)


def three_line_windows(truth):
    """Windows as three loose lines instead of a box with a middle line."""
    out = []
    for layer, kind, data in truth.items:
        if layer == "A-GLAZ" and data[1]:
            p = data[0]
            sides = sorted(((p[i], p[(i + 1) % 4]) for i in range(4)), key=lambda s: math.dist(*s))
            out += [(layer, kind, (list(s), False)) for s in sides[2:]]
        else:
            out.append((layer, kind, data))
    return _copy(truth, out)


def thick_leaves(truth):
    """Door leaves drawn as 35 mm thick rectangles."""
    out = []
    for layer, kind, data in truth.items:
        if layer == "A-DOOR" and kind == "poly":
            (ax, ay), (bx, by) = data[0]
            r = math.dist((ax, ay), (bx, by))
            nx, ny = -(by - ay) / r * 35, (bx - ax) / r * 35
            out.append((layer, kind, ([(ax, ay), (bx, by), (bx + nx, by + ny),
                                       (ax + nx, ay + ny)], True)))
        else:
            out.append((layer, kind, data))
    return _copy(truth, out)


def wrong_dimension(truth, error=150):
    """Change one written size so it no longer matches its line."""
    out, changed = [], None
    for layer, kind, data in truth.items:
        if layer == "A-ANNO-DIMS" and kind == "text" and changed is None and int(data[2]) > 2500:
            changed = str(int(data[2]) + error)
            data = (data[0], data[1], changed, data[3])
        out.append((layer, kind, data))
    return _copy(truth, out), changed


def no_dimensions(truth):
    return _copy(truth, [i for i in truth.items if i[0] != "A-ANNO-DIMS"])


def missing_door(truth):
    """Remove one door symbol, leaving an unexplained gap in the wall."""
    out, removed = [], 0
    for layer, kind, data in truth.items:
        if layer == "A-DOOR" and removed < 2:
            removed += 1
            continue
        out.append((layer, kind, data))
    return _copy(truth, out)


def dashed_swings(truth):
    """Door swings plotted as separate little strokes."""
    out = []
    for layer, kind, data in truth.items:
        if layer != "A-DOOR" or kind != "arc":
            out.append((layer, kind, data))
            continue
        (x, y), r, a0, a1 = data
        for n in range(12):
            a, b = (math.radians(a0 + (a1 - a0) * (n + part) / 11.6) for part in (0, 0.6))
            out.append((layer, "poly", ([(x + r * math.cos(a), y + r * math.sin(a)),
                                         (x + r * math.cos(b), y + r * math.sin(b))], False)))
    return _copy(truth, out)


def hatched_walls(truth):
    """Walls filled with diagonal strokes."""
    lines = [LineString(d[0]) for layer, _, d in truth.items if layer == "A-WALL"]
    walls = unary_union([
        p for p in polygonize(unary_union(lines)) if p.buffer(-130).is_empty
    ])
    strokes = []
    w, h = truth.size
    for n in range(int((w + h) / 90)):
        cut = walls.intersection(LineString([(n * 90, 0), (n * 90 - h, h)]))
        for part in getattr(cut, "geoms", [cut]):
            if part.length > 60:
                strokes.append(("A-PATT", "poly", (list(part.coords), False)))
    return _copy(truth, [*truth.items, *strokes])
