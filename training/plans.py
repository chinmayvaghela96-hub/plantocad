"""Random floor plans in many drawing styles, with exact answers for every wall and opening.

Everything here is invented, so the trained model carries nobody else's drawings.
Sizes are in millimetres. ``draw`` works on a Canvas that turns millimetres into pixels.
"""

import math
import random
from dataclasses import dataclass, field

import cv2
import numpy as np
import shapely
from PIL import Image, ImageDraw, ImageFont
from shapely.geometry import LineString, Polygon, box
from shapely.ops import substring

WALL, DOOR, WINDOW, SWING = 1, 2, 4, 8  # bits of the answer picture
FONTS = ["arial.ttf", "arialn.ttf", "calibri.ttf", "consola.ttf", "times.ttf", "verdana.ttf",
         "segoepr.ttf", "segoeprb.ttf", "Inkfree.ttf", "comic.ttf", "bahnschrift.ttf"]


@dataclass
class Opening:
    kind: str  # "swing" | "double" | "sliding" | "gap" | "window"
    at: tuple  # middle, on the centre line of the wall
    along: tuple  # direction of the wall
    width: float
    thick: float
    side: int = 1  # to which side a door opens
    hinge: int = 1  # at which end it hangs

    def place(self, a: float, n: float) -> tuple:
        """Point a along the wall and n across it, from the middle of the opening."""
        (x, y), (ux, uy) = self.at, self.along
        return x + ux * a - uy * n, y + uy * a + ux * n

    def box(self, extra: float = 0.0) -> Polygon:
        w, t = self.width / 2, self.thick / 2 + extra
        return Polygon([self.place(*p) for p in ((-w, -t), (w, -t), (w, t), (-w, t))])


@dataclass
class Plan:
    rooms: list
    walls: object
    openings: list = field(default_factory=list)
    outer: float = 230
    inner: float = 115
    clear: bool = False  # rooms are given inside the walls, not to their centre lines


def make(rnd: random.Random) -> Plan:
    """A layout: rooms cut from a rectangle, some corners left out, then openings."""
    w, h = rnd.uniform(5000, 17000), rnd.uniform(5000, 14000)
    outer = rnd.choice([230, 230, 200, 150, 250, 300, 115])
    inner = min(outer, rnd.choice([115, 115, 100, 75, 150, 230, 125]))
    if rnd.random() < 0.15:  # old houses and stone walls
        outer = rnd.uniform(350, 620)
        inner = rnd.choice([outer * 0.75, 230, 115, 150])
    cells = []

    def cut(x0, y0, x1, y1, depth):
        a, b = x1 - x0, y1 - y0
        if depth == 0 or (max(a, b) < 3600 and rnd.random() < 0.8) or max(a, b) < 2300:
            cells.append(box(x0, y0, x1, y1))
        elif (a > b) != (rnd.random() < 0.15) and a > 2300:
            x = x0 + a * rnd.uniform(0.3, 0.7)
            cut(x0, y0, x, y1, depth - 1)
            cut(x, y0, x1, y1, depth - 1)
        elif b > 2300:
            y = y0 + b * rnd.uniform(0.3, 0.7)
            cut(x0, y0, x1, y, depth - 1)
            cut(x0, y, x1, y1, depth - 1)
        else:
            cells.append(box(x0, y0, x1, y1))

    cut(0, 0, w, h, rnd.choice([2, 3, 4, 4]))
    for _ in range(rnd.choice([0, 0, 1, 2])):  # L and U shaped houses
        if len(cells) > 4:
            corner = rnd.choice(cells)
            rest = shapely.union_all([c for c in cells if c is not corner])
            if isinstance(rest, Polygon) and not rest.interiors:
                cells.remove(corner)
    floor = shapely.union_all(cells)
    if rnd.random() < 0.12:  # one slanting corner
        x0, y0, x1, y1 = floor.bounds
        c = rnd.uniform(1200, 2600)
        cutter = Polygon([(x0 - 1, y0 - 1), (x0 + c, y0 - 1), (x0 - 1, y0 + c)])
        cells = [c for c in (cell.difference(cutter) for cell in cells) if c.area > 1e6]
        floor = shapely.union_all(cells)
    lines = shapely.union_all([c.exterior for c in cells])
    inside = lines.buffer(inner / 2, cap_style="square", join_style="mitre").intersection(floor)
    walls = shapely.union_all([
        inside, floor.buffer(outer / 2, join_style="mitre").difference(
            floor.buffer(-outer / 2, join_style="mitre"))])
    plan = Plan(cells, walls, outer=outer, inner=inner)

    def add(line, thick, kinds, widths):
        add_opening(plan, rnd, line, thick, kinds, widths, outer)

    for i, a in enumerate(cells):
        for b in cells[i + 1:]:
            shared = a.exterior.intersection(b.exterior)
            for line in _straight(shared):
                if line.length > 1300 and rnd.random() < 0.72:
                    kinds = ["swing"] * 8 + ["gap", "sliding", "double"]
                    add(line, inner, kinds, [600, 700, 750, 800, 900, 900, 1000, 1200, 1500])
    entrances = 0
    for a in cells:
        for line in _straight(a.exterior.intersection(floor.exterior)):
            if line.length < 1300:
                continue
            if entrances < 1 + (rnd.random() < 0.4) and rnd.random() < 0.25:
                entrances += 1
                add(line, outer, ["swing"] * 4 + ["double", "sliding"],
                    [900, 1000, 1050, 1200, 1500, 1800])
            for _ in range(rnd.choice([0, 1, 1, 1, 2])):
                add(line, outer, ["window"], [600, 600, 900, 1200, 1500, 1800, 2100, 2400])
    plan.walls = walls.difference(shapely.union_all([o.box(1) for o in plan.openings]))
    return plan


def add_opening(plan, rnd, line, thick, kinds, widths, clear) -> None:
    """Put a door or window somewhere on a straight piece of wall, if there is room."""
    length = line.length
    width = min(rnd.choice(widths), length - 2 * clear - 100)
    if width < 450:
        return
    low, high = clear + 40 + width / 2, length - clear - 40 - width / 2
    near = rnd.random() < 0.45
    d = low + rnd.uniform(0, 150) if near and high - low > 200 else rnd.uniform(low, high)
    d = min(max(d, low), high)
    a, b = line.coords[0], line.coords[-1]
    u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    o = Opening(rnd.choice(kinds), (a[0] + u[0] * d, a[1] + u[1] * d), u, width, thick,
                rnd.choice([-1, 1]), rnd.choice([-1, 1]))
    if o.kind == "double" and width < 1000:
        o.kind = "swing"
    if o.kind == "swing" and width > 1200:
        o.width = rnd.uniform(800, 1100)
    zone = o.box(60).buffer(60)
    if any(zone.intersects(p.box(60)) for p in plan.openings):
        return
    # A partition ending inside the opening would be nonsense.
    if plan.walls.intersection(o.box(150).difference(o.box(2))).area > 900:
        return
    plan.openings.append(o)


def _straight(shape) -> list[LineString]:
    lines = shapely.line_merge(shape) if shape.geom_type != "LineString" else shape
    out = []
    for g in getattr(lines, "geoms", [lines]):
        if g.geom_type == "LineString":
            c = list(shapely.simplify(g, 0.5).coords)
            out += [LineString(p) for p in zip(c, c[1:])]
    return out


# --------------------------------------------------------------------------- #
# Drawing
# --------------------------------------------------------------------------- #


class Canvas:
    """Ink on white, drawn at twice the final size and then reduced."""

    FINE = 2

    def __init__(self, size, mm_per_px, origin, rnd, hand: float) -> None:
        self.w, self.h = size
        self.k = self.FINE / mm_per_px
        self.origin, self.rnd, self.hand = origin, rnd, hand
        self.ink = np.full((self.h * self.FINE, self.w * self.FINE), 255, np.uint8)
        self.answer = np.zeros((self.h, self.w), np.uint8)

    def px(self, points) -> np.ndarray:
        p = np.asarray(points, float)
        return np.stack([(p[:, 0] - self.origin[0]) * self.k,
                         self.h * self.FINE - (p[:, 1] - self.origin[1]) * self.k], 1)

    def _wobble(self, p: np.ndarray) -> np.ndarray:
        """What a hand does to a line: a slow drift, small ends that miss their corner."""
        if not self.hand or len(p) < 2:
            return p
        out = []
        for a, b in zip(p, p[1:]):
            size = float(np.hypot(*(b - a)))
            n = max(2, int(size / 14))
            t = np.linspace(0, 1, n)[:, None]
            drift = np.zeros((n, 2))
            for f in (1, 2, 5):
                phase = np.array([self.rnd.uniform(0, 6.3), self.rnd.uniform(0, 6.3)])
                drift += np.sin(f * 3.1 * t + phase) * self.hand * self.FINE / f
            over = self.rnd.uniform(-0.6, 1.6) * self.hand * self.FINE / max(size, 1)
            out.append(a + (b - a) * (t * (1 + 2 * over) - over) + drift * 0.5)
        return np.concatenate(out)

    def line(self, points, pen=1.0, closed=False, dash=None, gray=0, steady=False) -> None:
        p = self.px([*points, points[0]] if closed else points)
        if not steady and len(p) < 12:
            p = self._wobble(p)
        width = max(1, round(pen * self.FINE))
        if dash:
            path = LineString(p)
            on, off = (d * self.FINE for d in dash)
            d = 0.0
            while d < path.length:
                part = substring(path, d, min(d + on, path.length))
                if part.geom_type == "LineString":
                    self._stroke(np.array(part.coords), width, gray)
                d += on + off
        else:
            self._stroke(p, width, gray)

    def _stroke(self, p, width, gray) -> None:
        cv2.polylines(self.ink, [np.round(p * 16).astype(np.int32)], False, int(gray), width,
                      cv2.LINE_AA, 4)

    def fill(self, shape, gray) -> None:
        for g in getattr(shape, "geoms", [shape]):
            if g.is_empty or g.geom_type != "Polygon":
                continue
            rings = [np.round(self.px(r.coords) * 16).astype(np.int32)
                     for r in (g.exterior, *g.interiors)]
            cv2.fillPoly(self.ink, rings, int(gray), cv2.LINE_AA, 4)

    def mark(self, shape, bit: int) -> None:
        """Write the right answer for the pixels of a shape."""
        for g in getattr(shape, "geoms", [shape]):
            if g.is_empty or g.geom_type != "Polygon":
                continue
            rings = [np.round(self.px(r.coords) / self.FINE * 16 - 8).astype(np.int32)
                     for r in (g.exterior, *g.interiors)]
            mask = np.zeros_like(self.answer)
            cv2.fillPoly(mask, rings, 1, cv2.LINE_8, 4)
            self.answer |= mask * np.uint8(bit)

    def text(self, value, at, height, font, turn=0, gray=0, middle=True) -> None:
        size = max(6, int(height * self.k * 1.35))
        try:
            face = ImageFont.truetype(font, size)
        except OSError:
            face = ImageFont.load_default(size)
        x0, y0, x1, y1 = face.getbbox(value)
        tile = Image.new("L", (int(x1 - x0) + 4, int(y1 - y0) + 4), 255)
        ImageDraw.Draw(tile).text((2 - x0, 2 - y0), value, font=face, fill=int(gray))
        if turn:
            tile = tile.rotate(turn, expand=True, fillcolor=255)
        x, y = self.px([at])[0]
        if middle:
            x, y = x - tile.width / 2, y - tile.height / 2
        x, y = int(x), int(y)
        a = np.array(tile)
        sy, sx = max(0, -y), max(0, -x)
        ey, ex = min(a.shape[0], self.ink.shape[0] - y), min(a.shape[1], self.ink.shape[1] - x)
        if ey > sy and ex > sx:
            view = self.ink[y + sy:y + ey, x + sx:x + ex]
            np.minimum(view, a[sy:ey, sx:ex], out=view)

    def picture(self) -> np.ndarray:
        return cv2.resize(self.ink, (self.w, self.h), interpolation=cv2.INTER_AREA)


def arc(c, r, a0, a1, n=24):
    return [(c[0] + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             c[1] + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def render(plan: Plan, rnd: random.Random, mm_per_px: float, margin: float, size=None):
    """Return (ink picture, answer picture)."""
    x0, y0, x1, y1 = plan.walls.bounds
    size = size or (int((x1 - x0 + 2 * margin) / mm_per_px),
                    int((y1 - y0 + 2 * margin) / mm_per_px))
    hand = rnd.choice([0, 0, 0, rnd.uniform(0.3, 1.0), rnd.uniform(1.0, 2.4)])
    c = Canvas(size, mm_per_px, (x0 - margin, y0 - margin), rnd, hand)
    pen = rnd.uniform(0.7, 2.0) * min(1.5, 14 / mm_per_px + 0.4)
    font = rnd.choice(FONTS[6:10] if hand else FONTS)
    _floor(c, plan, rnd, pen, font)
    _walls(c, plan, rnd, pen)
    for o in plan.openings:
        _opening(c, o, rnd, pen)
    _outside(c, plan, rnd, pen, font, margin)
    c.mark(plan.walls, WALL)
    return c.picture(), c.answer


def _walls(c: Canvas, plan: Plan, rnd, pen) -> None:
    style = rnd.choice(["solid", "solid", "gray", "open", "open", "open", "hatch", "soft"])
    walls = plan.walls
    if style == "solid":
        c.fill(walls, rnd.choice([0, 0, 0, 40, 70]))
    elif style == "gray":
        c.fill(walls, rnd.randint(110, 200))
    elif style == "soft":
        c.fill(walls, rnd.randint(195, 232))
    elif style == "hatch":
        step = rnd.uniform(50, 160)
        x0, y0, x1, y1 = walls.bounds
        reach = (x1 - x0) + (y1 - y0)
        strokes = [LineString([(x0 + d, y0), (x0 + d - reach, y0 + reach)])
                   for d in np.arange(0, 2 * reach, step)]
        inside = shapely.intersection(walls, strokes)
        for line in inside:
            for g in getattr(line, "geoms", [line]):
                if g.geom_type == "LineString" and g.length > 20:
                    c.line(g.coords, pen * 0.5, gray=rnd.choice([0, 90]))
    if style != "solid" or rnd.random() < 0.3:
        thick = pen * rnd.choice([1, 1, 1.5, 2])
        faint = rnd.choice([0, 0, 0, 60])
        for g in getattr(walls, "geoms", [walls]):
            for ring in (g.exterior, *g.interiors):
                p = list(shapely.simplify(LineString(ring.coords), 0.5).coords)
                for a, b in zip(p, p[1:]):
                    c.line([a, b], thick, gray=faint)
    if rnd.random() < 0.25:  # columns at some corners
        spots = [p for r in plan.rooms for p in r.exterior.coords[:-1]]
        size = rnd.choice([230, 300, 380])
        for x, y in rnd.sample(spots, min(len(spots), rnd.randint(3, 10))):
            post = box(x - size / 2, y - size / 2, x + size / 2, y + size / 2)
            if any(post.intersects(o.box(30)) for o in plan.openings):
                continue
            c.fill(post, 0)
            c.mark(post, WALL)


def _opening(c: Canvas, o: Opening, rnd, pen) -> None:
    w, t = o.width / 2, o.thick / 2
    thin = pen * rnd.choice([0.7, 1])
    if o.kind == "gap":
        if rnd.random() < 0.3:
            for n in (-t, t):
                c.line([o.place(-w, n), o.place(w, n)], thin, dash=(6, 5))
        return
    if o.kind == "window":
        c.mark(o.box(), WINDOW)
        style = rnd.choice(["two", "three", "four", "one", "box", "fat", "sill"])
        rows = {"two": (-t, t), "three": (-t, 0, t), "four": (-t, -t / 3, t / 3, t),
                "one": (0,), "box": (-t, t, -t * 0.25, t * 0.25), "fat": (-t, t),
                "sill": (-t, 0, t)}[style]
        for n in rows:
            c.line([o.place(-w, n), o.place(w, n)], thin)
        if style in ("box", "fat", "sill"):
            for a in (-w, w):
                c.line([o.place(a, -t), o.place(a, t)], thin)
        if style == "fat":
            c.fill(Polygon([o.place(*p) for p in (
                (-w, -t / 3), (w, -t / 3), (w, t / 3), (-w, t / 3))]), rnd.choice([0, 80, 160]))
        if style == "sill":
            out = o.side * (t + rnd.uniform(40, 110))
            c.line([o.place(-w - 60, o.side * t), o.place(-w - 60, out), o.place(w + 60, out),
                    o.place(w + 60, o.side * t)], thin)
        if o.width >= 1000 and rnd.random() < 0.25:
            c.line([o.place(0, -t), o.place(0, t)], thin)
        return
    c.mark(o.box(), DOOR)
    if rnd.random() < 0.35:  # threshold lines
        for n in rnd.choice([(-t, t), (t,), (-t,)]):
            c.line([o.place(-w, n), o.place(w, n)], thin, gray=rnd.choice([0, 90]))
    if o.kind == "sliding":
        d = min(t * 0.4, 30)
        for lo, hi, n in ((-w, 0.06 * w, d), (-0.06 * w, w, -d)):
            c.line([o.place(lo, n - d * 0.7), o.place(hi, n - d * 0.7), o.place(hi, n + d * 0.7),
                    o.place(lo, n + d * 0.7)], thin, closed=True)
        return
    leaves = [(o.hinge, 2 * w)] if o.kind == "swing" else [(-1, w), (1, w)]
    opened = rnd.choice([90, 90, 90, 90, 90, 45, 60, 80])
    dash = (5, 4) if rnd.random() < 0.15 else None
    start = rnd.choice([1, 1, 1, 0, -1])  # the leaf hangs at this face of the wall
    fat = rnd.choice([0, 0, 35, 45])
    bare = rnd.random() < 0.06  # only the leaf, no arc
    for hinge, r in leaves:
        def spot(turn, reach, hinge=hinge):
            """Reach from the hinge at an angle measured from the closed leaf."""
            a = math.radians(turn)
            return o.place(hinge * w - hinge * reach * math.cos(a),
                           o.side * (start * t + reach * math.sin(a)))

        c.mark(Polygon([spot(0, 0), *(spot(i * 7.5, r) for i in range(13))]), SWING)
        leaf = [spot(0, 0), spot(opened, r)]
        if fat:
            (ax, ay), (bx, by) = leaf
            nx, ny = -(by - ay) / r * fat, (bx - ax) / r * fat
            c.line([*leaf, (bx + nx, by + ny), (ax + nx, ay + ny)], thin, closed=True)
        else:
            c.line(leaf, pen * rnd.choice([1, 1, 2]))
        if not bare:
            c.line([spot(opened * i / 24, r) for i in range(25)], thin, dash=dash)


NAMES = ["LIVING ROOM", "BED ROOM", "KITCHEN", "TOILET", "DINING", "M. BED", "POOJA", "STORE",
         "BATH", "BALCONY", "HALL", "PASSAGE", "WASH", "DRAWING", "Bedroom 2", "Kitchen",
         "Living", "W.C.", "UTILITY", "STUDY", "PORCH", "LOBBY", "Toilet", "OTTA", "FOYER"]


def written(mm: float, rnd, style: str) -> str:
    if style == "feet":
        inches = round(mm / 25.4)
        return f"{inches // 12}'-{inches % 12}\""
    if style == "metres":
        return f"{mm / 1000:.2f}" + rnd.choice(["", "m"])
    return f"{round(mm / 5) * 5}"


def _floor(c: Canvas, plan: Plan, rnd, pen, font) -> None:
    style = rnd.choice(["feet", "feet", "mm", "metres"])
    height = rnd.uniform(130, 260)
    furnish = rnd.random() < 0.75
    planks = rnd.choice([0, 0, 0, 0.3, 0.9])  # wooden floors, in some houses nearly everywhere
    for room in plan.rooms:
        x0, y0, x1, y1 = _free(room.buffer(-40 if plan.clear else -plan.outer / 2 - 40))
        w, h = x1 - x0, y1 - y0
        if w < 700 or h < 700:
            continue
        if rnd.random() < 0.12:  # floor tiles
            step = rnd.choice([300, 450, 600])
            gray = rnd.randint(60, 190)
            for x in np.arange(x0, x1, step):
                c.line([(x, y0), (x, y1)], pen * 0.4, gray=gray)
            for y in np.arange(y0, y1, step):
                c.line([(x0, y), (x1, y)], pen * 0.4, gray=gray)
        elif rnd.random() < planks:
            _boards(c, (x0, y0, x1, y1), rnd, pen)
        if furnish:
            for _ in range(rnd.randint(1, 4)):
                _piece(c, (x0, y0, x1, y1), rnd, pen * rnd.choice([0.6, 0.8, 1]))
        if rnd.random() < 0.9:
            cx = (x0 + x1) / 2 + rnd.uniform(-0.15, 0.15) * w
            cy = (y0 + y1) / 2 + rnd.uniform(-0.15, 0.15) * h
            c.text(rnd.choice(NAMES), (cx, cy), height, font)
            if rnd.random() < 0.75:
                size = f"{written(w, rnd, style)}{rnd.choice([' x ', ' X ', 'x'])}" \
                       f"{written(h, rnd, style)}"
                c.text(size, (cx, cy - 1.6 * height), height * rnd.uniform(0.7, 1), font)


def _free(room) -> tuple:
    """An upright rectangle inside a room of any shape."""
    if room.is_empty:
        return 0, 0, 0, 0
    if room.area > 0.98 * box(*room.bounds).area:
        return room.bounds
    p = room.representative_point()
    sides = [p.x, p.y, p.x, p.y]
    moving = {0: -100, 1: -100, 2: 100, 3: 100}
    while moving:
        for n, step in list(moving.items()):
            sides[n] += step
            if not room.contains(box(*sides)):
                sides[n] -= step
                del moving[n]
    return tuple(sides)


def _boards(c: Canvas, area, rnd, pen) -> None:
    """Floor boards: close parallel lines, now and then with joints."""
    x0, y0, x1, y1 = area
    step, gray = rnd.uniform(75, 230), rnd.choice([0, 0, 60, 120, 170])
    turned = rnd.random() < 0.5
    low, high, a, b = (x0, x1, y0, y1) if turned else (y0, y1, x0, x1)
    joints = rnd.random() < 0.3
    width = pen * rnd.uniform(0.35, 0.7)
    v = low + step * rnd.random()
    while v < high:
        c.line([(v, a), (v, b)] if turned else [(a, v), (b, v)], width, gray=gray)
        if joints:
            u = rnd.uniform(a, b)
            c.line([(v, u), (v + step, u)] if turned else [(u, v), (u, v + step)], width,
                   gray=gray)
        v += step


def _porch(c: Canvas, plan: Plan, rnd, pen) -> None:
    """A veranda or steps outside the walls: lines that look like a house but are not walls."""
    x0, y0, x1, y1 = plan.walls.bounds
    turned, far = rnd.random() < 0.5, rnd.random() < 0.5
    a, b = (y0, y1) if turned else (x0, x1)
    wide = rnd.uniform(0.2, 1.0) * (b - a)
    s = rnd.uniform(a, b - wide)
    deep = rnd.uniform(900, 2600)
    base = (x1 if far else x0) if turned else (y1 if far else y0)
    way = 1 if far else -1

    def at(u, v):
        return (base + way * v, u) if turned else (u, base + way * v)

    def rect(u0, v0, u1, v1, width=pen, **more):
        c.line([at(u0, v0), at(u1, v0), at(u1, v1), at(u0, v1)], width, closed=True, **more)

    rect(s, 0, s + wide, deep)
    if rnd.random() < 0.5:
        rect(s + 80, 0, s + wide - 80, deep - 80, pen * 0.6)
    if rnd.random() < 0.5:
        p, q = at(s, 0), at(s + wide, deep)
        _boards(c, (min(p[0], q[0]), min(p[1], q[1]), max(p[0], q[0]), max(p[1], q[1])), rnd, pen)
    if rnd.random() < 0.6:
        post = rnd.choice([120, 200, 300])
        for i in range(rnd.randint(2, 6) + 1):
            u = s + (wide - post) * i / 6
            rect(u, deep - post, u + post, deep)
    if rnd.random() < 0.6:
        run = min(wide, rnd.uniform(1000, 2400))
        u = s + (wide - run) * rnd.random()
        for i in range(rnd.randint(2, 7)):
            rect(u, deep + i * 280, u + run, deep + (i + 1) * 280, pen * 0.8)


def _piece(c: Canvas, room, rnd, pen) -> None:
    """One piece of furniture against a random wall of the room."""
    x0, y0, x1, y1 = room
    w, h = x1 - x0, y1 - y0
    turned = rnd.random() < 0.5
    flip = rnd.choice([-1, 1]), rnd.choice([-1, 1])
    near = rnd.choice([0, 0, 30, 80])
    a, b = (h, w) if turned else (w, h)
    slide = rnd.uniform(0, 1)

    def at(u, v):  # u along the wall, v away from it
        u, v = (u if flip[0] > 0 else a - u), (v + near if flip[1] > 0 else b - v - near)
        return (x0 + v, y0 + u) if turned else (x0 + u, y0 + v)

    def rect(u0, v0, u1, v1, **more):
        c.line([at(u0, v0), at(u1, v0), at(u1, v1), at(u0, v1)], pen, closed=True, **more)

    def round_(u, v, r, squash=1.0):
        c.line([at(u + r * math.cos(i / 24 * math.tau), v + squash * r * math.sin(
            i / 24 * math.tau)) for i in range(25)], pen)

    kind = rnd.choice(["bed", "sofa", "table", "wc", "basin", "counter", "stairs", "wardrobe",
                       "tub", "plant", "desk", "car", "stripes"])
    need = {"bed": (1900, 2100), "sofa": (1900, 850), "table": (1900, 1500), "wc": (450, 720),
            "basin": (600, 480), "counter": (1500, 620), "stairs": (2200, 950),
            "wardrobe": (1400, 620), "tub": (1650, 760), "plant": (500, 500),
            "desk": (1200, 1200), "car": (4300, 1900), "stripes": (1200, 400)}[kind]
    if need[0] > a or need[1] + near > b:
        return
    s = slide * (a - need[0])
    if kind == "bed":
        rect(s, 0, s + need[0], 2000)
        half = need[0] / 2
        for u in (s + 120, s + half + 60):
            rect(u, 100, u + half - 180, 480)
        c.line([at(s, 650), at(s + need[0], 650)], pen)
        if rnd.random() < 0.5:
            c.line([at(s, 650), at(s + 700, 1200)], pen)
    elif kind == "sofa":
        rect(s, 0, s + 1900, 850)
        rect(s + 180, 200, s + 1720, 850)
        c.line([at(s + 950, 200), at(s + 950, 850)], pen)
    elif kind == "table":
        rect(s + 300, 350, s + 1600, 1150)
        for u in (s + 500, s + 1050):
            rect(u, 60, u + 380, 320)
            rect(u, 1180, u + 380, 1440)
    elif kind == "wc":
        rect(s, 0, s + 450, 190)
        round_(s + 225, 440, 190, 1.35)
    elif kind == "basin":
        rect(s, 0, s + 600, 480)
        round_(s + 300, 240, 170)
        round_(s + 300, 240, 25)
    elif kind == "counter":
        c.line([at(0, 600), at(a, 600)], pen)
        rect(s + 300, 90, s + 950, 510)
        for u in (0.3, 0.7):
            round_(s + 1100 + 300 * u, 300, 90)
    elif kind == "stairs":
        steps = int((a - s) / 260) if rnd.random() < 0.5 else 8
        for i in range(steps + 1):
            c.line([at(s + i * 260, 0), at(s + i * 260, 950)], pen)
        c.line([at(s, 950), at(s + steps * 260, 950)], pen)
        c.line([at(s + 100, 475), at(s + steps * 230, 475)], pen)
    elif kind == "wardrobe":
        rect(s, 0, s + need[0], 600)
        if rnd.random() < 0.5:
            c.line([at(s, 0), at(s + need[0], 600)], pen)
            c.line([at(s, 600), at(s + need[0], 0)], pen)
        else:
            c.line([at(s, 300), at(s + need[0], 300)], pen)
            for u in np.arange(s + 100, s + need[0] - 50, 130):
                c.line([at(u, 80), at(u + 30, 520)], pen)
    elif kind == "tub":
        rect(s, 0, s + 1650, 760)
        c.line([at(s + 100, 100), at(s + 1300, 100), at(s + 1540, 380), at(s + 1300, 660),
                at(s + 100, 660)], pen, closed=True)
    elif kind == "plant":
        for r in (240, 150, 60):
            round_(s + 250, 250, r)
    elif kind == "desk":
        rect(s, 0, s + 1200, 600)
        round_(s + 600, 850, 230)
    elif kind == "car":
        rect(s, 100, s + 4200, 1800)
        rect(s + 1100, 250, s + 3000, 1650)
    else:
        for v in range(0, 400, 100):
            c.line([at(s, v), at(s + 1200, v)], pen)


def _outside(c: Canvas, plan: Plan, rnd, pen, font, margin) -> None:
    """Dimension rows, grid bubbles, titles and frames around the plan."""
    x0, y0, x1, y1 = plan.walls.bounds
    style = rnd.choice(["feet", "feet", "mm", "metres"])
    height = rnd.uniform(130, 230)
    xs = sorted({round(v, 1) for r in plan.rooms for v in (r.bounds[0], r.bounds[2])})
    ys = sorted({round(v, 1) for r in plan.rooms for v in (r.bounds[1], r.bounds[3])})
    ends = rnd.choice(["tick", "arrow", "dot"])

    def row(stops, level, upright):
        def at(s, o):
            return (level + o, s) if upright else (s, level + o)

        c.line([at(stops[0], 0), at(stops[-1], 0)], pen * 0.6)
        for s in stops:
            c.line([at(s, -120), at(s, 160)], pen * 0.6)
            if ends == "tick":
                c.line([at(s - 60, -60), at(s + 60, 60)], pen)
            elif ends == "dot":
                c.fill(shapely.Point(at(s, 0)).buffer(40), 0)
            else:
                for f in (-1, 1):
                    c.line([at(s + f * 110, 35), at(s, 0), at(s + f * 110, -35)], pen * 0.6)
        for a, b in zip(stops, stops[1:]):
            if b - a > 700:
                spot = at((a + b) / 2, -0.8 * height if upright else 0.8 * height)
                c.text(written(b - a, rnd, style), spot, height, font, 90 if upright else 0)

    if rnd.random() < 0.8 and margin > 900:
        gap = min(margin - 250, rnd.uniform(500, 1100))
        if rnd.random() < 0.85:
            row(xs, y0 - gap, False) if rnd.random() < 0.6 else row(xs, y1 + gap, False)
        if rnd.random() < 0.85:
            row(ys, x0 - gap, True) if rnd.random() < 0.6 else row(ys, x1 + gap, True)
        if margin > gap + 700:
            row([x0, x1], y0 - gap - 500, False)
            row([y0, y1], x0 - gap - 500, True)
    if rnd.random() < 0.2:
        for i, x in enumerate(xs):
            c.line([(x, y0 - margin * 0.8), (x, y1 + margin * 0.8)], pen * 0.5, dash=(18, 5),
                   gray=80)
            c.line(arc((x, y1 + margin * 0.8), 180, 0, 360), pen * 0.7)
            c.text(chr(65 + i % 26), (x, y1 + margin * 0.8), 160, font)
    if rnd.random() < 0.5:
        c.text(rnd.choice(["GROUND FLOOR PLAN", "FIRST FLOOR PLAN", "PLAN", "TYPICAL FLOOR"]),
               ((x0 + x1) / 2, y0 - margin * 0.9), height * 1.5, font)
        for n in range(rnd.choice([0, 1, 2])):  # underlined, sometimes twice
            y = y0 - margin * 0.9 - height * (1.1 + 0.35 * n)
            c.line([((x0 + x1) / 2 - 1400, y), ((x0 + x1) / 2 + 1400, y)], pen)
    if rnd.random() < 0.3:
        for _ in range(rnd.choice([1, 1, 2])):
            _porch(c, plan, rnd, pen)
    if rnd.random() < 0.15:  # the roof above
        o = rnd.uniform(300, 800)
        c.line([(x0 - o, y0 - o), (x1 + o, y0 - o), (x1 + o, y1 + o), (x0 - o, y1 + o)],
               pen * 0.7, closed=True, dash=(rnd.uniform(6, 16), rnd.uniform(3, 6)))
    if rnd.random() < 0.25 and margin > 900:  # title block
        top, m = y0 - margin * 0.55, margin * 0.97
        for y in (top, (top + y0 - m) / 2, y0 - m):
            c.line([(x0 - m, y), (x1 + m, y)], pen)
        for part in np.linspace(0, 1, rnd.randint(3, 6)):
            x = x0 - m + part * (x1 - x0 + 2 * m)
            c.line([(x, top), (x, y0 - m)], pen)
            c.text(rnd.choice(["SHEET 2", "SCALE 1:100", "DRAWN BY", "HOUSE", "DATE"]),
                   (x + 700, (top + y0 - m) / 2 + 90), height, font)
    if rnd.random() < 0.5:  # borders: one line, or two that are as far apart as wall faces
        m = margin * 0.96
        for _ in range(rnd.choice([1, 2, 2, 3])):
            frame = [(x0 - m, y0 - m), (x1 + m, y0 - m), (x1 + m, y1 + m), (x0 - m, y1 + m)]
            c.line(frame, pen * rnd.choice([1, 1, 2, 4]), closed=True, steady=True)
            m -= rnd.uniform(40, 420)
    for _ in range(rnd.choice([0, 0, 1, 2])):  # scale bars
        part, high = rnd.uniform(250, 1100), rnd.uniform(40, 170)
        bx = rnd.uniform(x0 - margin * 0.7, x1)
        by = rnd.choice([y0 - margin * rnd.uniform(0.3, 0.9), y1 + margin * rnd.uniform(0.3, 0.8)])
        two_rows = rnd.random() < 0.6
        for i in range(rnd.randint(3, 8)):
            for row in range(1 + two_rows):
                cell = box(bx + i * part, by + row * high, bx + (i + 1) * part,
                           by + (row + 1) * high)
                if (i + row) % 2:
                    c.fill(cell, 0)
                c.line(list(cell.exterior.coords)[:4], pen * 0.7, closed=True)
            c.text(str(i), (bx + i * part, by + high * 2 + height), height * 0.7, font)
