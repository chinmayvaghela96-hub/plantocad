"""Practice drawings in the manner of Indian approval plans, from real home layouts.

Such a plan draws a door as a plain box across the wall with a tag beside it (D1, MD), without a
swing; a window is the same box with a line or two along it (W, V). Every room has its size
written and measured by lines right across it. The homes come from ResPlan (see
fetch_resplan.py); everything drawn on them here is invented.
"""

import json
import math
import zipfile
from functools import cache

import numpy as np
import shapely
from shapely.affinity import scale, translate
from shapely.geometry import LineString, Point, Polygon, box

from .fetch_resplan import ZIP
from .plans import DOOR, WALL, WINDOW, Canvas, Opening, Plan, _opening, _outside

FACES = ["arial.ttf", "arial.ttf", "arialn.ttf", "romans.ttf", "calibri.ttf", "verdana.ttf",
         "consola.ttf", "times.ttf", "arialbd.ttf"]
DOORS = [["D", "D1", "D2"], ["D1", "D2", "D3"], ["MD", "D", "D1"], ["Md", "D1", "D2"],
         ["D", "FD", "SD"], ["D.", "D1.", "LD"], ["D", "D", "D"]]
WINDOWS = [["W", "W1", "V"], ["W1", "W2", "V1"], ["W", "KW", "V"], ["W1", "G.w", "V"],
           ["W", "W", "V"], ["SW", "W", "V1"]]


@cache
def _zip():
    archive = zipfile.ZipFile(ZIP)
    return archive, sorted(archive.namelist(), key=lambda n: int(n[:-5]))


def _home(rnd):
    archive, names = _zip()
    home = json.loads(archive.read(rnd.choice(names)))
    return (shapely.from_wkt(home["walls"]),
            [(n, shapely.from_wkt(s)) for n, s in home["rooms"]],
            [shapely.from_wkt(s) for s in home["balconies"]],
            [(k, *o) for k, *o in home["openings"]])


def _mirrored(part, at: float, upright: bool):
    """The home on the other side of a shared wall."""
    fx, fy = (-1, 1) if upright else (1, -1)

    def turn(shape):
        return scale(shape, fx, fy, origin=(at, 0) if upright else (0, at))

    def spot(p):
        return [2 * at - p[0], p[1]] if upright else [p[0], 2 * at - p[1]]

    walls, rooms, balconies, openings = part
    return (turn(walls), [(n, turn(r)) for n, r in rooms], [turn(b) for b in balconies],
            [(k, spot(m), [u[0] * fx, u[1] * fy], w, t) for k, m, u, w, t in openings])


def make(rnd) -> Plan:
    """One home, or two or four that mirror each other, with walls of two thicknesses."""
    whole = _home(rnd)
    for upright in rnd.choice([(), (), (), (True,), (False,), (True, False)]):
        x0, y0, x1, y1 = whole[0].bounds
        thick = float(np.median([o[4] for o in whole[3]]))
        at = (x1 if upright else y1) - thick / 2
        other = _mirrored(whole, at, upright)
        walls = shapely.union_all([whole[0], other[0]])
        # What lies in the shared wall, or hangs over into the other home, is left out.
        inside = [shapely.union_all([r for _, r in half[1]]) for half in (whole, other)]
        balconies, openings = [], []
        for half, there in ((whole, inside[1]), (other, inside[0])):
            reach = there.buffer(thick * 1.3)
            balconies += [b for b in half[2] if b.intersection(there).area < 0.02 * b.area]
            openings += [o for o in half[3] if not reach.contains(Point(o[1]))]
        whole = (walls, whole[1] + other[1], balconies, openings)
    walls, rooms, balconies, openings = whole
    shapes = [r for _, r in rooms if isinstance(r, Polygon)]
    if max(walls.bounds[2:]) - min(walls.bounds[:2]) > 48000 or len(shapes) < 3:
        raise ValueError("not a usable floor")
    now = float(np.median([o[4] for o in openings]))
    inner = rnd.choice([100, 115, 115, 115, 150, 150, 200, 230])
    less = (now - min(now, inner)) / 2
    made = [Opening("window" if k == "window" else "swing", tuple(m), tuple(u), w, t,
                    rnd.choice([1, -1]), rnd.choice([1, -1])) for k, m, u, w, t in openings]
    full = shapely.union_all([walls, *(o.box(1) for o in made)], grid_size=0.5)
    full = full.buffer(60, join_style="mitre").buffer(-60, join_style="mitre")
    thin = full.buffer(-less, join_style="mitre") if less > 5 else full
    # Thinner walls, with the rooms growing by as much; then the outer ones get their thickness.
    extra = rnd.choice([0, 0, 50, 80, 115])
    around = shapely.union_all([full, *shapes]).buffer(60, join_style="mitre").buffer(
        -60 - less, join_style="mitre")
    ring = around.buffer(extra, join_style="mitre").difference(around) if extra else Polygon()
    solid = shapely.make_valid(shapely.union_all([thin, ring], grid_size=0.5))
    kept = []
    for o in made:
        half = max(40.0, now / 2 - less)
        sides = [Point(o.place(0, s * (half + extra + 160))) for s in (1, -1)]
        outside = [not around.contains(p) for p in sides]
        low, high = -half, half
        if outside[0] and not outside[1]:
            high += extra
        elif outside[1] and not outside[0]:
            low -= extra
        mid = o.place(0, (low + high) / 2)
        o.at, o.thick, o.width = mid, high - low, max(450.0, o.width - 2 * less * (less > 20))
        if solid.intersection(o.box()).area > 0.85 * o.box().area:
            kept.append(o)
    names = [n for n, _ in rooms]
    plan = Plan(shapes, solid.difference(shapely.union_all([o.box(1) for o in kept])), kept,
                outer=inner + extra, inner=inner, clear=True)
    plan.names, plan.balconies, plan.solid = names, balconies, solid
    return plan


def _size(mm: float, how: str, rnd) -> str:
    if how == "feet":
        inches = round(mm / 25.4)
        return f"{inches // 12}'{inches % 12}\"" if rnd.random() < 0.5 else \
            f"{inches // 12}'-{inches % 12}\""
    return f"{mm / 1000:.2f}" if how == "metres" else f"{mm:.0f}"


def _tip(c, at, way, size, kind, pen, gray) -> None:
    """The end of a measuring line: an arrow head, a slanting tick or a dot."""
    (x, y), (u, v) = at, way
    if kind == "arrow":
        c.fill(Polygon([(x, y), (x - u * size - v * size / 4, y - v * size + u * size / 4),
                        (x - u * size + v * size / 4, y - v * size - u * size / 4)]), gray)
    elif kind == "tick":
        d = size * 0.45
        c.line([(x - d, y - d), (x + d, y + d)], pen * 1.3, gray=gray, steady=True)
    else:
        c.fill(Point(x, y).buffer(size / 4), gray)


def _measure(c, a, b, text, look, rnd) -> None:
    """A size line from a to b with its number in a gap of the line or beside it."""
    pen, gray, high, font, end, gap = look
    size = math.dist(a, b)
    if size < 300:
        return
    u = ((b[0] - a[0]) / size, (b[1] - a[1]) / size)
    mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
    turn = 90 if abs(u[1]) > 0.5 else 0
    room = high * 0.32 * len(text) + 40
    if gap and size > 3 * room:
        for p, q in ((a, (mid[0] - u[0] * room, mid[1] - u[1] * room)),
                     ((mid[0] + u[0] * room, mid[1] + u[1] * room), b)):
            c.line([p, q], pen, gray=gray, steady=True)
        c.text(text, mid, high, font, turn, gray)
    else:
        c.line([a, b], pen, gray=gray, steady=True)
        off = high * 0.75
        c.text(text, (mid[0] - u[1] * off, mid[1] + u[0] * off), high, font, turn, gray)
    _tip(c, a, (-u[0], -u[1]), high, end, pen, gray)
    _tip(c, b, u, high, end, pen, gray)


def _inside(c, plan, rnd, pen, font, how) -> None:
    """Names, written sizes and size lines of the rooms, and some floors with stairs or tiles."""
    high = rnd.uniform(110, 210)
    look = (pen * rnd.choice([0.6, 0.8, 1]), rnd.choice([0, 60, 110, 140]), high * 0.9, font,
            rnd.choice(["arrow", "arrow", "tick", "dot"]), rnd.random() < 0.6)
    lines = rnd.choice([0, 0.5, 0.8, 0.95])
    sized = rnd.random() < 0.8
    for name, room in zip(plan.names, plan.rooms):
        x0, y0, x1, y1 = room.bounds
        w, h = x1 - x0, y1 - y0
        if min(w, h) < 700:
            continue
        at = room.representative_point().coords[0]
        if w * h < 6e6 and rnd.random() < 0.05:  # a shaft, hatched
            step = rnd.uniform(90, 200)
            for d in np.arange(0, w + h, step):
                part = room.intersection(LineString([(x0 + d, y0), (x0 + d - h, y1)]))
                if part.geom_type == "LineString" and part.length > 50:
                    c.line(part.coords, pen * 0.6, gray=look[1], steady=True)
            name = rnd.choice(["OTS", "DUCT", "SHAFT"])
        elif min(w, h) > 1700 and w * h < 3e7 and rnd.random() < 0.10:
            _steps(c, room, rnd, pen, font, high)
            continue
        if rnd.random() < lines:
            y = rnd.uniform(y0 + 0.12 * h, y1 - 0.12 * h)
            cut = room.intersection(LineString([(x0 - 1, y), (x1 + 1, y)]))
            for g in shapely.get_parts(cut):
                if g.length > 500:
                    (ax, ay), (bx, by) = g.coords[0], g.coords[-1]
                    _measure(c, (ax, ay), (bx, by), _size(g.length, how, rnd), look, rnd)
        if rnd.random() < lines:
            x = rnd.uniform(x0 + 0.12 * w, x1 - 0.12 * w)
            cut = room.intersection(LineString([(x, y0 - 1), (x, y1 + 1)]))
            for g in shapely.get_parts(cut):
                if g.length > 500:
                    _measure(c, g.coords[0], g.coords[-1], _size(g.length, how, rnd), look, rnd)
        fit = min(1.0, w / (high * 0.62 * len(name)))
        c.text(name, (at[0], at[1] + high * 0.8), high * fit, font, gray=rnd.choice([0, 40, 90]))
        if sized:
            both = f"{_size(w, how, rnd)}{rnd.choice(['x', ' x ', 'X', ' X '])}" \
                   f"{_size(h, how, rnd)}"
            c.text(both, (at[0], at[1] - high * 0.8), high * min(1, fit * 1.1), font)


def _steps(c, room, rnd, pen, font, high) -> None:
    x0, y0, x1, y1 = room.bounds
    flat = x1 - x0 > y1 - y0
    a0, a1, b0, b1 = (x0, x1, y0, y1) if flat else (y0, y1, x0, x1)
    first = a0 + rnd.uniform(0, 0.3) * (a1 - a0)
    split = (b0 + b1) / 2
    gray = rnd.choice([0, 60, 110])

    def put(a, b):
        return (a, b) if flat else (b, a)

    for a in np.arange(first, a1 - rnd.choice([0, 900, 1100]), rnd.uniform(240, 300)):
        for lo, hi in ((b0, split - 40), (split + 40, b1)):
            c.line([put(a, lo), put(a, hi)], pen * 0.7, gray=gray, steady=True)
    for b in (split - 40, split + 40):
        c.line([put(first, b), put(a1 - 900, b)], pen * 0.7, gray=gray, steady=True)
    for word, b in zip(rnd.choice([("UP", "DN"), ("UP", ""), ("", "DN")]),
                       ((b0 + split) / 2, (split + b1) / 2)):
        if word:
            c.line([put(first + 250, b), put(a1 - 1200, b)], pen, gray=gray, steady=True)
            _tip(c, put(a1 - 1200, b), put(1, 0), 200, "arrow", pen, gray)
            c.text(word, put(first + 150, b), high, font)


def _boxed(c, o: Opening, rnd, look, tag) -> None:
    """A door or window as a box across the wall, with its tag."""
    pen, gray, door, window, high, font, beside = look
    w, t = o.width / 2, o.thick / 2
    style = window if o.kind == "window" else door
    c.mark(o.box(), WINDOW if o.kind == "window" else DOOR)
    for a in (-w, w):
        c.line([o.place(a, -t), o.place(a, t)], pen, gray=gray, steady=True)
    faces = () if style == "jambs" else (-t, t)
    for n in faces:
        c.line([o.place(-w, n), o.place(w, n)], pen, gray=gray, steady=True)
    rows = {"one": (0,), "two": (-t / 4, t / 4), "leaf": (t * 0.5,)}.get(style, ())
    for n in rows:
        c.line([o.place(-w, n), o.place(w, n)], pen * 0.8, gray=gray, steady=True)
    if style == "proud":  # the frame stands out of the wall a little
        out = o.side * (t + rnd.uniform(30, 90))
        c.line([o.place(-w, o.side * t), o.place(-w, out), o.place(w, out),
                o.place(w, o.side * t)], pen, gray=gray, steady=True)
    if tag:
        n = 0 if not beside else o.side * (t + high * rnd.uniform(0.5, 1.3))
        turn = 90 if abs(o.along[1]) > 0.5 and rnd.random() < 0.4 else 0
        c.text(tag, o.place(rnd.uniform(-0.4, 0.4) * w, n), high, font, turn,
               rnd.choice([0, 60, 110]))


def render(plan: Plan, rnd, mm_per_px: float, margin: float):
    """Return (ink picture, answer picture)."""
    x0, y0, x1, y1 = plan.walls.bounds
    size = (int((x1 - x0 + 2 * margin) / mm_per_px), int((y1 - y0 + 2 * margin) / mm_per_px))
    c = Canvas(size, mm_per_px, (x0 - margin, y0 - margin), rnd, 0)
    pen = rnd.uniform(0.5, 1.5) * min(1.4, 12 / mm_per_px + 0.4)
    font, how = rnd.choice(FACES), rnd.choice(["metres", "metres", "metres", "mm", "feet"])
    gray = rnd.choice([0, 0, 50, 90, 130])
    if rnd.random() < 0.3:
        _around(c, plan, rnd, pen, font, how, margin)
    _inside(c, plan, rnd, pen, font, how)
    fill = rnd.choice(["none"] * 7 + ["solid", "gray", "hatch", "hatch"])
    parts = [g for g in shapely.get_parts(plan.walls) if isinstance(g, Polygon)]
    if fill in ("solid", "gray"):
        c.fill(plan.walls, 0 if fill == "solid" else rnd.randint(130, 225))
    if fill == "hatch":
        step, reach = rnd.uniform(40, 140), (x1 - x0) + (y1 - y0)
        strokes = [LineString([(x0 + d, y0), (x0 + d - reach, y0 + reach)])
                   for d in np.arange(0, 2 * reach, step)]
        for part in shapely.get_parts(shapely.intersection(plan.walls, strokes)):
            if part.geom_type == "LineString" and part.length > 20:
                c.line(part.coords, pen * 0.5, gray=rnd.choice([60, 120]), steady=True)
    thick = pen * rnd.choice([1, 1, 1.3, 1.8])
    for g in parts:
        for ring in (g.exterior, *g.interiors):
            p = list(shapely.simplify(LineString(ring.coords), 0.5).coords)
            for a, b in zip(p, p[1:]):
                c.line([a, b], thick, gray=gray, steady=True)
    _columns(c, plan, rnd, fill)
    high = rnd.uniform(90, 190)
    door = rnd.choice(["box"] * 6 + ["swing"] * 3 + ["jambs", "leaf", "proud"])
    window = rnd.choice(["one", "one", "two", "two", "box", "proud"])
    look = (pen * rnd.choice([0.7, 1, 1]), rnd.choice([gray, gray, 0, 110]), door, window, high,
            font, rnd.random() < 0.55)
    tags, shades = rnd.random() < (0.95 if door == "box" else 0.7), rnd.random() < 0.4
    of_door, of_window = rnd.choice(DOORS), rnd.choice(WINDOWS)
    for o in plan.openings:
        if o.kind == "window":
            tag = of_window[2] if o.width < 800 else rnd.choice(of_window[:2])
        else:
            tag = of_door[0] if o.width > 950 else rnd.choice(of_door[1:])
        tag = tag if tags and rnd.random() < 0.95 else ""
        if o.kind != "window" and door == "swing":
            _opening(c, o, rnd, pen)
            if tag:
                c.text(tag, o.place(0, -o.side * (o.thick / 2 + high)), high, font)
        else:
            _boxed(c, o, rnd, look, tag)
        if o.kind == "window" and shades:
            _shade(c, plan, o, rnd, pen, font, high)
    for b in plan.balconies:
        if isinstance(b, Polygon):
            ring = list(shapely.simplify(b.exterior, 5).coords)
            c.line(ring, pen, gray=gray, steady=True)
            inner = b.buffer(-rnd.choice([50, 75, 100]), join_style="mitre")
            if isinstance(inner, Polygon) and not inner.is_empty and rnd.random() < 0.6:
                c.line(list(inner.exterior.coords), pen, gray=gray, steady=True)
            c.text(rnd.choice(["BALCONY", "Balcony", "SITOUT"]),
                   b.representative_point().coords[0], high * 0.9, font)
    if rnd.random() < 0.5:
        _outside(c, plan, rnd, pen, font, margin)
    c.mark(plan.walls, WALL)
    return c.picture(), c.answer


def _columns(c, plan, rnd, fill) -> None:
    """Solid posts where walls meet, as wide as the wall or wider."""
    if rnd.random() < 0.3:
        return
    spots = [p for r in plan.rooms for p in r.exterior.coords[:-1]]
    a, b = rnd.choice([(230, 380), (230, 450), (300, 600), (200, 300), (300, 300)])
    shut = shapely.union_all([o.box(20) for o in plan.openings])
    near = plan.solid.buffer(5)
    for x, y in rnd.sample(spots, min(len(spots), rnd.randint(4, 24))):
        w, h = (a, b) if rnd.random() < 0.5 else (b, a)
        post = box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        # Pushed into the wall: a post seldom stands out into the room on both sides.
        where = post.intersection(near)
        if where.is_empty or post.intersects(shut):
            continue
        cx, cy = where.centroid.coords[0]
        post = translate(post, cx - x, cy - y)
        if post.intersects(shut):
            continue
        c.fill(post, 0 if fill != "gray" else rnd.choice([0, 60]))
        c.mark(post, WALL)


def _shade(c, plan, o, rnd, pen, font, high) -> None:
    """The sunshade over a window: a thin box outside the wall that is no wall."""
    for side in (1, -1):
        mid = Point(o.place(0, side * (o.thick / 2 + 200)))
        if any(r.contains(mid) for r in plan.rooms):
            continue
        w, near, far = o.width / 2 + 150, o.thick / 2, o.thick / 2 + rnd.choice([450, 600])
        c.line([o.place(-w, side * near), o.place(-w, side * far), o.place(w, side * far),
                o.place(w, side * near)], pen * 0.7, gray=rnd.choice([0, 90, 140]), steady=True)
        if rnd.random() < 0.4:
            c.text(rnd.choice(["Sunshade", "SUNSHADE", "S.S"]),
                   o.place(0, side * (near + far) / 2), high * 0.7, font,
                   90 if abs(o.along[1]) > 0.5 else 0, 90)
        return


def _around(c, plan, rnd, pen, font, how, margin) -> None:
    """Grid lines through the columns and the boundary of the plot."""
    x0, y0, x1, y1 = plan.walls.bounds
    far = margin * 0.8
    if rnd.random() < 0.6:
        gray, dash = rnd.choice([60, 120, 160]), rnd.choice([(14, 4), (20, 5), None])
        corners = np.array([p for r in plan.rooms for p in r.exterior.coords[:-1]])
        for axis in (0, 1):
            spots = corners[:, axis].tolist()
            for at in rnd.sample(spots, min(len(spots), rnd.randint(2, 6))):
                a, b = ((at, y0 - far), (at, y1 + far)) if axis == 0 else \
                    ((x0 - far, at), (x1 + far, at))
                c.line([a, b], pen * 0.6, dash=dash, gray=gray, steady=True)
    if rnd.random() < 0.6 and margin > 900:
        off = [rnd.uniform(0.3, 0.9) * margin for _ in range(4)]
        plot = box(x0 - off[0], y0 - off[1], x1 + off[2], y1 + off[3])
        c.line(list(plot.exterior.coords), pen * rnd.choice([1, 1.5, 2]), steady=True)
        look = (pen * 0.7, 60, rnd.uniform(110, 200), font, "arrow", True)
        y, x = (y0 + y1) / 2, (x0 + x1) / 2
        for a, b in (((x0 - off[0], y), (x0, y)), ((x1, y), (x1 + off[2], y)),
                     ((x, y0 - off[1]), (x, y0)), ((x, y1), (x, y1 + off[3]))):
            _measure(c, a, b, _size(math.dist(a, b), how, rnd), look, rnd)
