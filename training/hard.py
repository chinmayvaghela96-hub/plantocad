"""The awkward cases: turned and round buildings, odd doors, busy hatches, notes over the walls,
other drawings beside the plan. Used for drawings from 200,000 on (see train.py)."""

import math
import random

import numpy as np
import shapely
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, Point, Polygon, box

from . import plans, swiss
from .plans import DOOR, FONTS, SWING, WALL, WINDOW, Canvas, Opening, Plan, arc


def make(rnd: random.Random, real: bool = False) -> Plan:
    """``real``: only layouts of flats that were built."""
    plan = swiss.make(rnd) if rnd.random() < 0.55 or real else plans.make(rnd)
    if rnd.random() < 0.3 and not plan.clear:
        _bay(plan, rnd)
    if rnd.random() < 0.25:
        _shafts(plan, rnd)
    if rnd.random() < 0.35:
        _turn(plan, rnd.choice([rnd.uniform(-45, 45), 45, 30, -30, rnd.uniform(-12, 12)]))
    return plan


def _turn(plan: Plan, angle: float) -> None:
    middle = plan.walls.centroid
    plan.walls = rotate(plan.walls, angle, middle)
    plan.rooms = [rotate(r, angle, middle) for r in plan.rooms]
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    for o in plan.openings:
        p = rotate(Point(o.at), angle, middle)
        o.at, o.along = (p.x, p.y), (o.along[0] * c - o.along[1] * s,
                                     o.along[0] * s + o.along[1] * c)


def _bay(plan: Plan, rnd) -> None:
    """A round or many-sided bay in an outside wall."""
    floor = shapely.union_all(plan.rooms)
    sides = [g for g in plans._straight(floor.exterior) if g.length > 3200]
    if not sides:
        return
    side = rnd.choice(sides)
    r = rnd.uniform(1000, min(2600, side.length / 2 - 400))
    at = side.interpolate(rnd.uniform(r + 300, side.length - r - 300))
    points = 48 if rnd.random() < 0.65 else rnd.choice([6, 8])
    ring = Polygon(arc((at.x, at.y), r, 0, 360, points)[:-1])
    t = plan.outer / 2
    if ring.buffer(t + 60).intersects(shapely.union_all([o.box(80) for o in plan.openings])):
        return
    shell = ring.buffer(t, join_style="mitre").difference(ring.buffer(-t, join_style="mitre"))
    shell = shell.difference(floor.buffer(0))
    mouth = ring.buffer(-t, join_style="mitre")
    outside = plan.walls.difference(mouth) if rnd.random() < 0.8 else plan.walls
    plan.walls = shapely.union_all([outside, shell])


def _shafts(plan: Plan, rnd) -> None:
    """Lifts and ducts: small walled boxes inside a room."""
    for room in rnd.sample(plan.rooms, min(len(plan.rooms), rnd.randint(1, 2))):
        x0, y0, x1, y1 = plans._free(room.buffer(-plan.outer / 2 - 700))
        w, h = rnd.uniform(900, 2300), rnd.uniform(900, 2300)
        if x1 - x0 < w or y1 - y0 < h:
            continue
        a, b = rnd.uniform(x0, x1 - w), rnd.uniform(y0, y1 - h)
        shell = box(a, b, a + w, b + h)
        if any(shell.buffer(900).intersects(o.box()) for o in plan.openings):
            continue
        walls = shell.difference(shell.buffer(-plan.inner))
        plan.walls = shapely.union_all([plan.walls, walls])
        line = LineString([(a, b + plan.inner / 2), (a + w, b + plan.inner / 2)])
        o = Opening("sliding", line.interpolate(0.5, normalized=True).coords[0], (1, 0),
                    min(w - 2 * plan.inner - 100, 900), plan.inner)
        if o.width > 500:
            plan.openings.append(o)
            plan.walls = plan.walls.difference(o.box(1))


def render(plan: Plan, rnd: random.Random, mm_per_px: float, margin: float):
    x0, y0, x1, y1 = plan.walls.bounds
    size = (int((x1 - x0 + 2 * margin) / mm_per_px), int((y1 - y0 + 2 * margin) / mm_per_px))
    c = Canvas(size, mm_per_px, (x0 - margin, y0 - margin), rnd,
               rnd.choice([0, 0, rnd.uniform(0.3, 1.2), rnd.uniform(1.0, 2.6)]))
    pen = rnd.uniform(0.6, 2.2) * min(1.5, 14 / mm_per_px + 0.4)
    font = rnd.choice(FONTS)
    plans._floor(c, plan, rnd, pen, font)
    for room in plan.rooms:
        if rnd.random() < 0.3:
            _object(c, room, plan, rnd, pen)
    if rnd.random() < 0.45:
        _filled(c, plan, rnd, pen)
    else:
        plans._walls(c, plan, rnd, pen)
    for o in plan.openings:
        if rnd.random() < 0.3:
            _odd(c, o, rnd, pen)
        else:
            plans._opening(c, o, rnd, pen)
    plans._outside(c, plan, rnd, pen, font, margin)
    if rnd.random() < 0.3 and margin > 1200:
        _elevation(c, plan, rnd, pen, margin)
    for step in (_inside_sizes, _notes, _section, _axes):
        if rnd.random() < 0.3:
            step(c, plan, rnd, pen, font)
    c.mark(plan.walls, WALL)
    return c.picture(), c.answer


def _edges(c, shape, pen, gray=0) -> None:
    for g in getattr(shape, "geoms", [shape]):
        for ring in (g.exterior, *g.interiors):
            p = list(shapely.simplify(LineString(ring.coords), 0.5).coords)
            for a, b in zip(p, p[1:]):
                c.line([a, b], pen, gray=gray)


def _strokes(c, shape, lines, pen, gray) -> None:
    for line in shapely.intersection(shape, lines):
        for g in getattr(line, "geoms", [line]):
            if g.geom_type == "LineString" and g.length > 15:
                c.line(g.coords, pen, gray=gray)


def _filled(c, plan, rnd, pen) -> None:
    """Brick, dots, crossed lines, a plaster line, or walls that are only one thin edge."""
    walls, style = plan.walls, rnd.choice(["brick", "dots", "cross", "plaster", "faint", "wash"])
    x0, y0, x1, y1 = walls.bounds
    gray = rnd.choice([0, 0, 70, 120])
    if style == "wash":  # painted by hand: uneven gray
        c.fill(walls, rnd.randint(120, 225))
        for _ in range(40):
            p = Point(rnd.uniform(x0, x1), rnd.uniform(y0, y1)).buffer(rnd.uniform(200, 900))
            c.fill(walls.intersection(p), rnd.randint(110, 225))
    elif style == "cross":
        step, reach = rnd.uniform(60, 180), (x1 - x0) + (y1 - y0)
        for way in (1, -1):
            start = x0 if way < 0 else x1
            _strokes(c, walls, [LineString([(start - way * d + way * reach, y0),
                                            (start - way * d, y0 + reach)])
                                for d in np.arange(0, 2 * reach, step)], pen * 0.45, gray)
    elif style == "brick":
        step = rnd.uniform(70, 120)
        _strokes(c, walls, [LineString([(x0, y), (x1, y)]) for y in np.arange(y0, y1, step)],
                 pen * 0.4, gray)
        _strokes(c, walls, [LineString([(x, y0), (x, y1)])
                            for x in np.arange(x0, x1, step * 2.6)], pen * 0.4, gray)
    elif style == "dots":
        count = int(min(9000, walls.area / rnd.uniform(4000, 16000)))
        xs = np.array([[rnd.uniform(x0, x1), rnd.uniform(y0, y1)] for _ in range(count * 6)])
        r = rnd.uniform(8, 22)
        for x, y in xs[shapely.contains_xy(walls, xs[:, 0], xs[:, 1])]:
            c.line([(x - r, y), (x + r, y)], pen * 0.6, gray=gray)
    elif style == "plaster":
        _edges(c, walls.buffer(-rnd.uniform(12, 25), join_style="mitre"), pen * 0.5, gray)
        if rnd.random() < 0.5:
            c.fill(walls.buffer(-25, join_style="mitre"), rnd.randint(90, 220))
    _edges(c, walls, pen * (0.6 if style == "faint" else rnd.choice([1, 1, 1.6])), gray)


def _odd(c, o, rnd, pen) -> None:
    """Openings drawn in rarer ways."""
    w, t = o.width / 2, o.thick / 2
    thin = pen * rnd.choice([0.6, 0.8, 1])
    if o.kind == "gap":
        return
    if o.kind == "window":
        c.mark(o.box(), WINDOW)
        way = rnd.choice(["crossed", "panes", "open", "dashed", "reveal"])
        c.line([o.place(-w, 0), o.place(w, 0)], thin, dash=(6, 4) if way == "dashed" else None)
        if way == "crossed":
            for n in (-t, t):
                c.line([o.place(-w, n), o.place(w, n)], thin)
            c.line([o.place(-w, -t), o.place(w, t)], thin)
            c.line([o.place(-w, t), o.place(w, -t)], thin)
        elif way == "panes":
            for a in np.linspace(-w, w, rnd.randint(3, 6)):
                c.line([o.place(a, -t), o.place(a, t)], thin)
            for n in (-t, t):
                c.line([o.place(-w, n), o.place(w, n)], thin)
        elif way == "open":  # casements that stand open outside
            for a in (-1, 1):
                r = w
                c.line([o.place(a * w, o.side * t), o.place(a * w, o.side * (t + r))], thin)
                c.line([o.place(a * w - a * r * math.sin(k / 12 * math.pi / 2),
                                o.side * (t + r * math.cos(k / 12 * math.pi / 2)))
                        for k in range(13)], thin * 0.8, gray=rnd.choice([0, 90]))
        elif way == "reveal":
            for n in (-t, -t * 0.5, t):
                c.line([o.place(-w, n), o.place(w, n)], thin)
        return
    c.mark(o.box(), DOOR)
    if o.kind in ("swing", "double"):
        way = rnd.choice(["fold", "pocket", "both", "roller"])
    else:
        way = "roller"
    if way == "fold":
        n = rnd.choice([2, 4])
        points = [o.place(-w + 2 * w * k / (2 * n), o.side * (t if k % 2 == 0 else t + 2 * w / n))
                  for k in range(n + 1)]
        c.line(points, pen)
        c.mark(Polygon([o.place(-w, o.side * t), *points[1:], o.place(0, o.side * t)]).buffer(0),
               SWING)
    elif way == "pocket":  # runs into the wall
        d = min(20, t * 0.4)
        c.line([o.place(-w * rnd.uniform(0.2, 0.9), -d), o.place(w * 1.8, -d),
                o.place(w * 1.8, d), o.place(-w * 0.5, d)], thin, closed=True)
    elif way == "both":  # swings to both sides
        for side in (-1, 1):
            path = [o.place(-w + 2 * w * math.cos(k / 16 * math.pi / 2),
                            side * 2 * w * math.sin(k / 16 * math.pi / 2)) for k in range(17)]
            c.line(path, thin)
            c.mark(Polygon([o.place(-w, 0), *path]).buffer(0), SWING)
            c.line([o.place(-w, 0), path[-1]], pen)
    else:
        c.line([o.place(-w, 0), o.place(w, 0)], pen, dash=(rnd.uniform(4, 9), rnd.uniform(2, 5)))
        if rnd.random() < 0.5:
            for n in (-t, t):
                c.line([o.place(-w, n), o.place(w, n)], thin * 0.7)


def _object(c, room, plan, rnd, pen) -> None:
    """Round stairs, lifts, rails, pianos, voids: things with walls' looks that are not walls."""
    x0, y0, x1, y1 = plans._free(room.buffer(-plan.outer / 2 - 60))
    w, h = x1 - x0, y1 - y0
    if min(w, h) < 1500:
        return
    kind = rnd.choice(["spiral", "u-stairs", "void", "rail", "grid", "posts", "thick", "piano"])
    cx, cy = rnd.uniform(x0 + 750, x1 - 750), rnd.uniform(y0 + 750, y1 - 750)
    if kind == "spiral":
        r = min(cx - x0, x1 - cx, cy - y0, y1 - cy, 1300)
        c.line(arc((cx, cy), r, 0, 360, 48), pen, closed=True)
        c.line(arc((cx, cy), 90, 0, 360, 16), pen, closed=True)
        for k in range(rnd.randint(10, 18)):
            a = math.tau * k / 16
            c.line([(cx + 90 * math.cos(a), cy + 90 * math.sin(a)),
                    (cx + r * math.cos(a), cy + r * math.sin(a))], pen * 0.8)
    elif kind == "u-stairs":
        deep, wide = min(h, 3200), min(w, 2300)
        for k in range(int((deep - 900) / 270)):
            y = y0 + k * 270
            c.line([(x0, y), (x0 + wide, y)], pen * 0.8)
        for d in (-50, 50):
            c.line([(x0 + wide / 2 + d, y0), (x0 + wide / 2 + d, y0 + deep - 900)], pen)
        c.line([(x0 + wide, y0), (x0 + wide, y0 + deep), (x0, y0 + deep)], pen)
        c.line([(x0, y0 + deep * 0.4), (x0 + wide, y0 + deep * 0.55)], pen)  # cut mark
    elif kind == "void":
        c.line([(x0, y0), (x1, y1)], pen * 0.6, dash=rnd.choice([None, (8, 5)]))
        c.line([(x0, y1), (x1, y0)], pen * 0.6, dash=rnd.choice([None, (8, 5)]))
    elif kind == "rail":  # two lines close together, as thick as a thin wall
        d = rnd.uniform(40, 120)
        for n in (0, d):
            c.line([(x0, cy + n), (cx, cy + n)], pen * 0.8)
    elif kind == "grid":
        for k in range(rnd.randint(3, 8)):
            c.line([(cx - 700 + k * 200, cy - 600), (cx - 700 + k * 200, cy + 600)], pen * 0.6)
            c.line([(cx - 700, cy - 600 + k * 170), (cx + 700, cy - 600 + k * 170)], pen * 0.6)
    elif kind == "posts":
        size = rnd.choice([200, 300, 450])
        spot = Point(cx, cy).buffer(size / 2) if rnd.random() < 0.5 else box(
            cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2)
        c.fill(spot, 0)
        c.mark(spot, WALL)
    elif kind == "thick":  # a counter or kitchen top drawn with a heavy pen
        c.line([(x0, cy), (cx, cy), (cx, y1)], pen * rnd.uniform(1.5, 3))
        c.line([(x0, cy - 600), (cx + 600, cy - 600), (cx + 600, y1)], pen)
    else:
        c.line([(cx - 700, cy - 400), (cx + 700, cy - 400), (cx + 700, cy + 100),
                *[(cx + 700 - 14 * k, cy + 100 + 500 * math.sin(k / 100 * math.pi / 1.4))
                  for k in range(0, 101, 5)]], pen, closed=True)


def _inside_sizes(c, plan, rnd, pen, font) -> None:
    """Sizes written through the rooms, crossing doors and walls."""
    x0, y0, x1, y1 = plan.walls.bounds
    height = rnd.uniform(110, 200)
    for _ in range(rnd.randint(1, 4)):
        upright = rnd.random() < 0.5
        lo, hi = (y0, y1) if upright else (x0, x1)
        level = rnd.uniform(x0, x1) if upright else rnd.uniform(y0, y1)
        stops = sorted(rnd.uniform(lo, hi) for _ in range(rnd.randint(2, 5)))

        def at(s, o, upright=upright, level=level):
            return (level + o, s) if upright else (s, level + o)

        c.line([at(stops[0], 0), at(stops[-1], 0)], pen * 0.5)
        for s in stops:
            c.line([at(s - 60, -60), at(s + 60, 60)], pen * 0.8)
        for a, b in zip(stops, stops[1:]):
            if b - a > 800:
                c.text(str(round(b - a)), at((a + b) / 2, 0.8 * height), height, font,
                       90 if upright else 0)


def _notes(c, plan, rnd, pen, font) -> None:
    """Hand notes, clouds, arrows and stamps on top of everything."""
    x0, y0, x1, y1 = plan.walls.bounds
    for _ in range(rnd.randint(1, 5)):
        x, y = rnd.uniform(x0, x1), rnd.uniform(y0, y1)
        what = rnd.choice(["words", "cloud", "arrow", "stamp", "scribble"])
        gray = rnd.choice([0, 60, 130])
        if what == "words":
            c.text(rnd.choice(["remove wall", "new door", "check size", "see detail 4", "NEW",
                               "as built", "F.F.L. +450", "exist.", "lvl. +0.45", "2'-6\" sill"]),
                   (x, y), rnd.uniform(130, 320), rnd.choice(FONTS[6:10]), rnd.uniform(-25, 25),
                   gray)
        elif what == "cloud":
            r = rnd.uniform(500, 1500)
            c.line([(x + r * (1 + 0.08 * abs(math.sin(8 * a))) * math.cos(a),
                     y + 0.7 * r * (1 + 0.08 * abs(math.sin(8 * a))) * math.sin(a))
                    for a in np.linspace(0, math.tau, 120)], pen * 1.4, gray=gray)
        elif what == "arrow":
            u, v = x + rnd.uniform(-2500, 2500), y + rnd.uniform(-2500, 2500)
            c.line([(x, y), (u, v)], pen, gray=gray)
            c.fill(Point(x, y).buffer(50), gray)
        elif what == "stamp":
            r = rnd.uniform(400, 900)
            for k in (1, 0.8):
                c.line(arc((x, y), r * k, 0, 360, 48), pen, closed=True, gray=max(90, gray))
            c.text("APPROVED", (x, y), r * 0.25, font, rnd.uniform(-30, 30), max(90, gray))
        else:
            c.line([(x + rnd.gauss(0, 500), y + rnd.gauss(0, 300)) for _ in range(9)], pen * 1.3,
                   gray=gray)


def _section(c, plan, rnd, pen, font) -> None:
    x0, y0, x1, y1 = plan.walls.bounds
    x = rnd.uniform(x0, x1)
    c.line([(x, y0 - 600), (x, y1 + 600)], pen * rnd.choice([1, 2]), dash=(rnd.uniform(14, 30), 6))
    for y in (y0 - 600, y1 + 600):
        c.fill(Polygon([(x, y - 120), (x + 320, y), (x, y + 120)]), 0)
        c.text("A", (x - 200, y), 220, font)


def _axes(c, plan, rnd, pen, font) -> None:
    """Grid lines that run along inside the walls."""
    for r in rnd.sample(plan.rooms, min(5, len(plan.rooms))):
        for line in plans._straight(r.exterior)[:2]:
            (ax, ay), (bx, by) = line.coords
            c.line([(2 * ax - bx, 2 * ay - by), (2 * bx - ax, 2 * by - ay)], pen * 0.5,
                   dash=(16, 5), gray=rnd.choice([0, 90, 150]))


def _elevation(c, plan, rnd, pen, margin) -> None:
    """A front view beside the plan: it has windows and doors, but nothing to trace."""
    x0, y0, x1, y1 = plan.walls.bounds
    wide, high = (x1 - x0) * rnd.uniform(0.4, 0.9), min(margin * 0.7, 3600)
    k = high / 3600
    base = translate(box(0, 0, wide, 3000 * k), x0, y1 + margin * 0.15)
    a, b, d, e = base.bounds
    c.line([(a, b), (d, b), (d, e), (a, e)], pen, closed=True)
    c.line([(a - 300, e), ((a + d) / 2, e + 600 * k), (d + 300, e)], pen, closed=True)
    c.line([(a - 800, b), (d + 800, b)], pen * 2.5)
    u = a + 400
    while u + 1200 < d:
        door = rnd.random() < 0.25
        size, low, top = rnd.uniform(700, 1200), 0 if door else 900 * k, 2100 * k
        for inset in (0, 60):
            c.line([(u + inset, b + low + inset), (u + size - inset, b + low + inset),
                    (u + size - inset, b + top - inset), (u + inset, b + top - inset)], pen * 0.7,
                   closed=True)
        c.line([(u + size / 2, b + low), (u + size / 2, b + top)], pen * 0.7)
        u += size + rnd.uniform(500, 1600)
