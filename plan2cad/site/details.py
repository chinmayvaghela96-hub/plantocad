"""Detail sheets of a floor plan: toilets, kitchens, stairs and the electrical layout."""

import math
from collections.abc import Callable
from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .. import fittings
from ..model import DrawingError
from . import fitout, wiring
from .drawing import INK, SOFT, Drawing, H, W
from .drawing import SIDE as PANEL
from .rooms import Fit, Plan, Room, typed

SCALES = (20, 25, 30, 40, 50, 60, 75, 100, 125, 150, 200, 250)
COLORS = {"A-WALL": 7, "A-DOOR": 1, "A-GLAZ": 4, "A-FIXT": 5, "A-TILE": 8, "A-FLOR-SLPE": 3,
          "A-STRS": 2, "A-RAIL": 6, "A-ELEV": 7, "A-SLAB": 8, "TEXT": 7, "DIMENSIONS": 8,
          "E-LITE": 30, "E-POWR": 1, "E-WIRE": 8, "E-BORD": 5}
WALL_FILL, FIT, GLASS, TILE = "#c9ced6", "#1f4fa3", "#0a86b8", "#e6ebf2"
OPEN = 30.0  # square metres: more than a toilet or kitchen alone
NAMES = {"wc": "WC", "basin": "Wash basin", "shower": "Shower", "sink": "Sink", "hob": "Gas hob",
         "fridge": "Fridge", "counter": "Worktop"}
STANDARD = "IS 2064:1993"


@dataclass
class Wish:
    tall: float = 3.0  # floor to floor
    slab: float = 0.125
    tile: float = 2.1  # tiles in a toilet, up from the floor
    sunk: float = 0.3  # how much lower the toilet slab lies
    worktop: float = 0.8
    fresh: bool = False  # new fittings even where the plan shows some
    use: str = "house"  # house, flats or other: for the stair rules
    sheets: tuple[str, ...] = ("toilet", "kitchen", "stair", "wiring")


@dataclass
class Pane:
    """One view of a sheet; ``draw`` puts its lower left corner at a point."""

    title: str
    wide: float
    tall: float
    draw: Callable
    beside: float = 0.0  # millimetres on paper for words on its right


def compose(name: str, panes: list[Pane], per=(15.0, 16.0)) -> Drawing:
    """All views at one usual scale, in rows, as large as the sheet allows."""
    paper = W - PANEL - 34, H - 44
    for scale in SCALES:
        k = scale / 1000
        rows, x, y, high = [[]], 0.0, 0.0, 0.0
        for p in panes:
            w, t = p.wide + (2 * per[0] + p.beside) * k, p.tall + (2 * per[1] + 4) * k
            if x and x + w > paper[0] * k:
                rows.append([])
                x, y, high = 0.0, y + high, 0.0
            rows[-1].append((p, x + per[0] * k))
            x, high = x + w, max(high, t)
        wide = max(x, *(at + p.wide + (per[0] + p.beside) * k for r in rows for p, at in r))
        if wide <= paper[0] * k and y + high <= paper[1] * k:
            break
    k = scale / 1000
    total = y + high
    out = Drawing((0, 0, wide, total), name, colors=COLORS, scale=scale)
    top = total
    for row in rows:
        high = max(p.tall for p, _ in row) + (2 * per[1] + 4) * k
        for p, x in row:
            foot = top - high + (per[1] + 4) * k
            p.draw(out, x, foot)
            out.text((x + p.wide / 2, foot - (per[1] - 1) * k), p.title, "TEXT", 2.8, bold=True)
        top -= high
    return out


def make(plan: Plan, wish: Wish) -> list[Drawing]:
    out, notes = [], []
    for room in plan.rooms:
        if room.kind == "toilet" and "toilet" in wish.sheets:
            out.append(_toilet(plan, room, wish))
        elif room.kind == "kitchen" and "kitchen" in wish.sheets:
            out.append(_kitchen(plan, room, wish))
    if "stair" in wish.sheets:
        for n, stair in enumerate(plan.stairs, 1):
            name = "Stair" if len(plan.stairs) == 1 else f"Stair {n}"
            out.append(stair_sheet(plan, stair, name, wish))
    if "wiring" in wish.sheets and plan.rooms:
        out.append(wiring.sheet(plan, compose, Pane))
    if not out:
        raise DrawingError("No toilet, kitchen or stair was found. Rooms need their names on the "
                           "plan, such as TOILET or KITCHEN. Or type the size of one room.")
    missing = [w for w, k in (("toilet", "toilet"), ("kitchen", "kitchen")) if w in wish.sheets
               and not any(r.kind == k for r in plan.rooms)]
    if missing:
        notes.append(f"No room named {' or '.join(missing)} was found on this plan.")
    for d in out:
        d.notes += [*plan.notes, *notes, "A first proposal: the architect decides. Confirm sizes "
                    "with the makers of the fittings before work starts."]
    return out


def one(kind: str, wide: float, deep: float, wish: Wish) -> list[Drawing]:
    """The sheet of one room of a given size."""
    plan = typed(kind, wide, deep)
    if kind == "stair":
        stair, fits = stair_for(wide, deep, wish.tall, wish.use)
        plan.stairs = [stair]
        return [stair_sheet(plan, stair, "Stair", wish, fits)]
    return make(plan, replace(wish, sheets=(kind,)))


# --------------------------------------------------------------------------- #
# The room from above
# --------------------------------------------------------------------------- #


def _shift(shape, x, y):
    return affinity.translate(shape, x, y)


def _plan_pane(plan: Plan, room: Room, fits: list[Fit], extra=None) -> Pane:
    x0, y0, x1, y1 = room.shape.bounds
    rim = 0.3
    window = box(x0 - rim, y0 - rim, x1 + rim, y1 + rim)

    def draw(d: Drawing, x, y):
        ox, oy = x - x0 + rim, y - y0 + rim

        def put(s):
            return _shift(s, ox, oy)

        near = window.intersection(room.shape.buffer(rim, join_style="mitre"))
        d.area(put(plan.walls.intersection(near)), "A-WALL", WALL_FILL, INK, 0.35)
        _openings(d, room.openings, put, near)
        if fits and all(f.drawn for f in fits) or room.lines and not fits:
            for line in room.lines:
                d.line(put(line).coords, "A-FIXT", FIT, 0.18)
        else:
            for f in fits:
                symbol(d, room, f, ox, oy)
        for n, (p, way, length) in enumerate(room.sides):
            if length >= (0.5 if room.shape.area < OPEN else 1.5):
                out = np.array([way[1], -way[0]])
                spots = [p + way * t - out * d.mm(5) for t in np.linspace(0.12, 0.88, 21) * length]
                at = min(spots, key=lambda q: sum(Point(q).distance(f.shape) < d.mm(3) for f in fits
                                                  if f.kind != "counter") * 9 + sum(
                    Point(q).distance(o.swing) < d.mm(3) for o in room.openings
                    if o.swing is not None) * 9 + np.hypot(*(q - p - way * length / 2)))
                at = at + (ox, oy)
                _letter(d, at, out, "ABCDEFGHIJKL"[n % 12])
            if room.shape.area < OPEN or length > 1.5:
                _chain(d, room, n, fits, ox, oy, rim)
        if extra:
            extra(d, ox, oy)

    return Pane("Plan", x1 - x0 + 2 * rim, y1 - y0 + 2 * rim, draw)


def _letter(d: Drawing, at, way, text) -> None:
    """The sign of a wall view: a letter and which way it looks."""
    r = d.mm(2.0)
    ring = [(at[0] + r * math.cos(a), at[1] + r * math.sin(a))
            for a in np.linspace(0, 2 * math.pi, 17)[:-1]]
    d.area(Polygon(ring), "TEXT", "#ffffff", INK, 0.13)
    side = np.array([-way[1], way[0]])
    d.area(Polygon([at + way * r * 1.7, at + way * r * 0.8 + side * r * 0.6,
                    at + way * r * 0.8 - side * r * 0.6]), "TEXT", INK)
    d.text(at, text, "TEXT", 2.0)


def _openings(d: Drawing, openings, put, near=None) -> None:
    for o in openings:
        shape = o.shape if near is None else o.shape.intersection(near)
        for part in shapely.get_parts(shape):
            if part.geom_type != "Polygon" or part.area < 1e-4:
                continue
            frame = np.array(shapely.oriented_envelope(part).exterior.coords)
            a, b, c, e = frame[:4]
            if (np.hypot(*(b - a)) < np.hypot(*(c - b))) == (o.width > 0.35):
                a, b, c, e = b, c, e, a
            if o.kind == "window":
                d.area(put(part), "A-GLAZ", "#ffffff", GLASS, 0.25)
                d.line(put(LineString([(a + e) / 2, (b + c) / 2])).coords, "A-GLAZ", GLASS, 0.18)
            else:
                d.area(put(part), "A-DOOR", "#ffffff", None)
        if o.swing is not None:
            ring = np.array(o.swing.exterior.coords)
            leaf = [ring[0], ring[-2] if o.shape.distance(Point(ring[1])) < 0.06 else ring[1]]
            d.line(put(LineString(leaf)).coords, "A-DOOR", "#a3541a", 0.35)
            d.line(put(LineString(ring[1:-1])).coords, "A-DOOR", "#a3541a", 0.13)


def _chain(d: Drawing, room: Room, n: int, fits, ox, oy, rim) -> None:
    """Sizes along a side: its openings, the middle of each fitting and the whole."""
    p, way, length = room.sides[n]
    if length < 0.3:
        return
    marks = {0.0, length}
    for a, b, _ in room.cuts(n):
        marks |= {a, b}
    for f in fits:
        if f.side == n and f.kind != "counter":
            marks |= {(f.a + f.b) / 2} if f.kind in ("wc", "basin", "sink", "hob") else {f.a, f.b}
    line = [m for m in sorted(marks)]
    line = [m for i, m in enumerate(line) if i == 0 or m - line[i - 1] > 0.03]
    line[-1] = length

    def at(t):
        return p + way * t + (ox, oy)

    off = -(rim + d.mm(4))
    if len(line) > 2:
        for a, b in zip(line, line[1:]):
            if b - a > 1e-3:
                d.dim(at(a), at(b), off, size=1.9)
        off -= d.mm(6)
    if len(line) > 2 or not any(abs(w @ way) > 0.99 and abs(size - length) < 0.02
                                for _, w, size in room.sides[:n]):
        d.dim(at(0), at(length), off, size=1.9)


def symbol(d: Drawing, room: Room, f: Fit, ox=0.0, oy=0.0) -> None:
    """A fitting from above."""
    p, way, _ = room.sides[f.side]
    into = np.array([-way[1], way[0]])
    m, wide = (f.a + f.b) / 2, f.b - f.a

    def at(s, t):
        return p + way * (m + s) + into * t + (ox, oy)

    def ring(cx, ct, rs, rt, count=24):
        return [at(cx + rs * math.cos(a), ct + rt * math.sin(a))
                for a in np.linspace(0, 2 * math.pi, count + 1)[:-1]]

    def rect(s0, t0, s1, t1):
        return [at(s0, t0), at(s1, t0), at(s1, t1), at(s0, t1)]

    def line(points, width=0.25, closed=True, dash=False):
        d.line(points, "A-FIXT", FIT, width, closed, dash)

    half = wide / 2
    if f.kind == "wc":
        line(rect(-half, 0, half, 0.19))
        line(ring(0, 0.19 + (f.deep - 0.19) / 2, half * 0.95, (f.deep - 0.19) / 2))
        line(ring(0, 0.2 + (f.deep - 0.19) / 2, half * 0.62, (f.deep - 0.19) * 0.34), 0.13)
    elif f.kind == "basin":
        line(rect(-half, 0, half, f.deep))
        line(ring(0, f.deep * 0.55, half * 0.76, f.deep * 0.33), 0.13)
        line(ring(0, 0.05, 0.02, 0.02, 10), 0.13)
    elif f.kind == "shower":
        line(rect(-half, 0, half, f.deep), 0.25, True, True)
        line(ring(0, 0.28, 0.1, 0.1), 0.18)
        line([at(0, 0), at(0, 0.28)], 0.18, False)
    elif f.kind == "sink":
        line(rect(-half + 0.05, 0.08, half - 0.05, f.deep - 0.1), 0.25)
        line(ring(0, f.deep * 0.45, 0.03, 0.03, 10), 0.13)
    elif f.kind == "hob":
        line(rect(-half, 0.08, half, f.deep - 0.06), 0.25)
        for s in (-0.15, 0.15):
            line(ring(s, f.deep * 0.5, 0.09, 0.09), 0.18)
            line(ring(s, f.deep * 0.5, 0.04, 0.04, 12), 0.13)
    elif f.kind == "fridge":
        line(rect(-half, 0.02, half, f.deep))
        line([at(-half, 0.02), at(half, f.deep)], 0.13, False)
    else:
        line(rect(-half, 0, half, f.deep), 0.35)


# --------------------------------------------------------------------------- #
# The walls of the room, seen from inside
# --------------------------------------------------------------------------- #


def _wall_pane(room: Room, n: int, fits: list[Fit], wish: Wish) -> Pane:
    p, way, length = room.sides[n]
    clear = wish.tall - wish.slab

    def draw(d: Drawing, x, y):
        def flip(a, b):  # from inside, the far end of the side is on the left
            return x + length - b, x + length - a

        def rect(x0, z0, x1, z1, layer="A-ELEV", color=INK, width=0.25, fill=None):
            shape = box(x0, y + z0, x1, y + z1)
            if fill:
                d.area(shape, layer, fill, color, width)
            else:
                d.line(shape.exterior.coords[:-1], layer, color, width, closed=True)

        top = min(wish.tile, clear) if room.kind == "toilet" else 0
        bands = [(0.0, top)] if top else [(wish.worktop, wish.worktop + 0.6)]
        doors = [(a, b, o) for a, b, o in room.cuts(n)]
        for z0, z1 in bands:
            rect(x, z0, x + length, z1, "A-TILE", "#b9c2cf", 0.13, "#f3f6fa")
            for z in np.arange(z0 + 0.3, z1 - 0.01, 0.3):
                d.line([(x, y + z), (x + length, y + z)], "A-TILE", "#d3dae3", 0.09)
            for s in np.arange(0.6, length - 0.01, 0.6):
                d.line([(x + s, y + z0), (x + s, y + z1)], "A-TILE", "#d3dae3", 0.09)
        for a, b, o in doors:
            low, high = o.heights
            s, e = flip(a, b)
            rect(s, low, e, high, "A-DOOR" if o.kind == "door" else "A-GLAZ",
                 "#a3541a" if o.kind == "door" else GLASS, 0.3, "#ffffff")
            inside = 0.05
            rect(s + inside, low + (0 if o.kind == "door" else inside), e - inside, high - inside,
                 "A-DOOR" if o.kind == "door" else "A-GLAZ",
                 "#a3541a" if o.kind == "door" else GLASS, 0.13)
        for f in fits:
            if f.side == n:
                _front(rect, d, f, *flip(f.a, f.b), y, wish)
            elif f.kind == "counter":  # its end, cut where it meets this wall
                a, b, off, _ = fitout._along(room, n, f.shape)
                if off < 0.02 and b - a > 0.05:
                    s, e = flip(a, b)
                    rect(s, 0.1, e, wish.worktop, "A-FIXT", FIT, 0.25, "#eef3fb")
        d.line([(x, y), (x + length, y)], "A-ELEV", INK, 0.5)
        rect(x, 0, x + length, clear, width=0.35)
        marks = {0.0, clear}
        for low, high in {o.heights for _, _, o in doors}:
            levels = sorted({0.0, low, high})
            for a, b in zip(levels, levels[1:]):
                d.dim((x + length, y + a), (x + length, y + b), -d.mm(4), size=1.9)
        if room.kind == "kitchen" and any(f.side == n for f in fits):
            marks |= {wish.worktop, wish.worktop + 0.6}
        elif top:
            marks.add(top)
        marks = sorted(marks)
        for a, b in zip(marks, marks[1:]):
            if b - a > 0.03:
                d.dim((x, y + a), (x, y + b), d.mm(4), size=1.9)
        line = sorted({0.0, length, *(round(length - v, 4) for a, b, _ in doors for v in (a, b)),
                       *(round(length - (f.a + f.b) / 2, 4) for f in fits
                         if f.side == n and f.kind not in ("counter", "shower"))})
        for a, b in zip(line, line[1:]):
            if b - a > 0.03:
                d.dim((x + a, y), (x + b, y), -d.mm(4), size=1.9)

    return Pane(f"Wall {'ABCDEFGHIJKL'[n % 12]}", length, clear, draw)


def _front(rect, d: Drawing, f: Fit, s, e, y, wish: Wish) -> None:
    """A fitting seen from the front."""
    m, white = (s + e) / 2, "#ffffff"

    def fix(x0, z0, x1, z1, width=0.25, fill=white):
        rect(x0, z0, x1, z1, "A-FIXT", FIT, width, fill)

    def oval(cx, cz, rx, rz, width=0.18):
        d.line([(cx + rx * math.cos(a), y + cz + rz * math.sin(a))
                for a in np.linspace(0, 2 * math.pi, 25)[:-1]], "A-FIXT", FIT, width, closed=True)

    if f.kind == "wc":
        fix(s, 0.42, e, 0.82)
        d.area(Polygon([(s, y + 0.42), (e, y + 0.42), (e - 0.09, y), (s + 0.09, y)]), "A-FIXT",
               white, FIT, 0.25)
    elif f.kind == "basin":
        d.area(Polygon([(s, y + wish.worktop), (e, y + wish.worktop), (e - 0.1, y + 0.62),
                        (s + 0.1, y + 0.62)]), "A-FIXT", white, FIT, 0.25)
        fix(m - 0.015, wish.worktop, m + 0.015, wish.worktop + 0.12)
        fix(m - 0.225, 1.2, m + 0.225, 1.9, 0.18, "#eaf4f8")
        d.text((m, y + 1.55), "MIRROR", "TEXT", 1.6, color=SOFT)
    elif f.kind == "shower":
        fix(m - 0.075, 1.0, m + 0.075, 1.08)
        d.line([(m, y + 1.08), (m, y + 2.05)], "A-FIXT", FIT, 0.25)
        oval(m, 2.07, 0.1, 0.03)
        d.text((m, y + 0.8), "MIXER 1.00", "TEXT", 1.6, color=SOFT)
    elif f.kind == "counter":
        top = wish.worktop
        fix(s, top - 0.04, e, top, 0.25, "#cfd8e6")
        fix(s, 0.1, e, top - 0.04)
        count = max(1, round((e - s) / 0.55))
        for i in range(1, count):
            x = s + (e - s) * i / count
            d.line([(x, y + 0.1), (x, y + top - 0.04)], "A-FIXT", FIT, 0.13)
    elif f.kind == "sink":
        fix(m - 0.015, wish.worktop, m + 0.015, wish.worktop + 0.28, 0.18)
        d.line([(s + .06, y + wish.worktop - .04), (s + .1, y + wish.worktop - .24),
                (e - .1, y + wish.worktop - .24), (e - .06, y + wish.worktop - .04)], "A-FIXT",
               FIT, 0.13, dash=True)
    elif f.kind == "hob":
        fix(s, wish.worktop, e, wish.worktop + 0.06)
        d.area(Polygon([(s, y + 1.5), (e, y + 1.5), (m + 0.13, y + 1.75), (m + 0.13, y + 2.2),
                        (m - 0.13, y + 2.2), (m - 0.13, y + 1.75)]), "A-FIXT", white, FIT, 0.18)
        d.text((m, y + 1.6), "HOOD", "TEXT", 1.6, color=SOFT)
    elif f.kind == "fridge":
        fix(s, 0.03, e, 1.75)
        d.line([(s, y + 1.2), (e, y + 1.2)], "A-FIXT", FIT, 0.18)


# --------------------------------------------------------------------------- #
# Toilet and kitchen
# --------------------------------------------------------------------------- #


def _fits(room: Room, wish: Wish, how) -> tuple[list[Fit], list[str], bool]:
    if room.lines and not wish.fresh and sum(s.length for s in room.lines) > 1.5:
        return fitout.drawn(room), [], True
    return *how(room), False


def _walls(room: Room, fits, wish) -> list[Pane]:
    big = [n for n, (_, _, length) in enumerate(room.sides) if length >= 0.5]
    if len(big) > 8 or room.shape.area > OPEN:  # an open plan: the walls with fittings, the longest
        used = {f.side for f in fits}
        big = sorted(sorted(big, key=lambda n: (n not in used, -room.sides[n][2]))[:4])
    return [_wall_pane(room, n, fits, wish) for n in big]


def _sizes(out: Drawing, room: Room, fits: list[Fit], own: bool, lost: list[str]) -> None:
    if room.shape.area > OPEN:
        out.check(None, "This is an open plan, so only its main walls are drawn",
                  "Draw a line between kitchen and living room to get a sheet of the kitchen alone")
    if own:
        known = [NAMES[f.kind] for f in fits]
        text = "The fittings on your plan were kept."
        text += f" Known: {', '.join(known)}" if known else " None was known by its size, so the " \
            "wall views show no fittings"
        out.check(None, text, "Choose New fittings to get a proposal instead")
    for thing in lost:
        out.check(False, f"No room for {NAMES.get(thing, thing).lower()}",
                  "Every place along the walls was tried, with the doors kept free")
    if fits:
        out.table("Fittings", ["Fitting", "Wide", "Deep", "On wall"], [
            [NAMES[f.kind], round(f.b - f.a, 2), round(f.deep, 2), "ABCDEFGHIJKL"[f.side % 12]]
            for f in fits])


def _toilet(plan: Plan, room: Room, wish: Wish) -> Drawing:
    wanted = ("wc", "basin", "shower")
    word = room.name.lower()
    if "powder" in word or word.replace(".", "").replace(" ", "").startswith("wc"):
        wanted = ("wc", "basin")
    fits, lost, own = _fits(room, wish, lambda r: fitout.toilet(r, wanted))
    trap = _trap(room, fits)

    def slope(d: Drawing, ox, oy):
        at = np.array(trap.coords[0])
        r = 0.05
        d.area(Point(at + (ox, oy)).buffer(r), "A-FLOR-SLPE", "#ffffff", "#2f7d46", 0.25)
        d.text(at + (ox, oy - d.mm(2.6)), "FT", "TEXT", 1.6, color="#2f7d46")
        busy = shapely.union_all([f.shape for f in fits if f.kind != "shower"] or [Polygon()])
        far = shapely.get_coordinates(room.shape.buffer(-0.25).difference(busy.buffer(0.1)))
        if not len(far):
            return
        for q in far[np.argsort(-np.hypot(*(far - at).T))][:2]:
            a, b = q + (at - q) * 0.1 + (ox, oy), q + (at - q) * 0.45 + (ox, oy)
            _arrow(d, a, b, "A-FLOR-SLPE", "#2f7d46")

    panes = [_plan_pane(plan, room, fits, slope), *_walls(room, fits, wish),
             _floor_pane(room, wish)]
    out = compose(room.name, panes)
    x0, y0, x1, y1 = room.shape.bounds
    area = room.shape.area
    least, narrow = (2.8, 1.2) if "shower" in wanted else (1.1, 0.9)
    out.check(area >= least - 0.005 and min(x1 - x0, y1 - y0) >= narrow - 0.005 or None,
              f"{area:.2f} sq m, {min(x1 - x0, y1 - y0):.2f} m wide",
              f"NBC 2016 Part 3 advises {least} sq m and {narrow} m wide")
    glass = sum(b - a for n in range(len(room.sides)) for a, b, _ in room.cuts(n, "window"))
    out.check(glass >= 0.4 or None, "It has a window or ventilator" if glass >= 0.4 else
              "No window found. Add a shaft or an exhaust fan", "CGDCR 13.4.4 asks for 0.25 sq m")
    _sizes(out, room, fits, own, lost)
    if not own and fits:
        _comfort(out, room, fits)
    out.table("Heights, m", None, [
        ["Tiles up to", wish.tile], ["Basin rim", wish.worktop], ["Mirror from", 1.2],
        ["Shower mixer", 1.0], ["Shower head", 2.07], ["Slab lower by", wish.sunk]])
    out.notes += [f"Basin, mirror and shower heights keep to {STANDARD}. Floor slope 1:100 to the "
                  "trap, mixer height and the depth of the sunken slab are common practice, no "
                  "official number was found: confirm them with the plumber."]
    return out


def _trap(room: Room, fits: list[Fit]) -> Point:
    shower = next((f for f in fits if f.kind == "shower"), None)
    if shower:
        door = fitout.door_at(room)
        spots = [Point(c) for c in shapely.get_coordinates(shower.shape.buffer(-0.15))]
        return max(spots, key=lambda q: q.distance(door))
    busy = shapely.union_all([f.shape for f in fits]) if fits else Polygon()
    inner = room.shape.buffer(-0.15).difference(busy.buffer(0.08))
    spots = [Point(c) for c in shapely.get_coordinates(inner)] or [room.shape.centroid]
    return max(spots, key=lambda q: q.distance(fitout.door_at(room)))


def _comfort(out: Drawing, room: Room, fits: list[Fit]) -> None:
    for f in fits:
        length, m = room.sides[f.side][2], (f.a + f.b) / 2
        if f.kind == "basin":
            gap = min(m, length - m)
            out.check(gap >= 0.495 or None, f"Basin axis {gap * 1000:.0f} mm from the side wall",
                      f"{STANDARD} advises 500 mm")
        elif f.kind == "wc":
            gap = min(m, length - m)
            out.check(gap >= 0.395 or None, f"WC axis {gap * 1000:.0f} mm from the side wall",
                      "400 mm is comfortable")
    doors = fitout.blocked(room, 0.45)
    out.check(all(f.shape.intersection(doors).area < 1e-3 for f in fits),
              "The door and the floor inside it are free")


def _arrow(d: Drawing, a, b, layer, color) -> None:
    a, b = np.asarray(a), np.asarray(b)
    way = (b - a) / max(np.hypot(*(b - a)), 1e-9)
    side, h = np.array([-way[1], way[0]]), d.mm(2)
    d.line([a, b], layer, color, 0.18)
    d.area(Polygon([b, b - way * h + side * h * 0.35, b - way * h - side * h * 0.35]), layer, color)


def _floor_pane(room: Room, wish: Wish) -> Pane:
    """The build-up of a sunken floor."""
    wide, sunk, wall = 1.5, wish.sunk, 0.15
    tall = sunk + 2 * wish.slab + 0.25

    def draw(d: Drawing, x, y):
        zero = y + sunk + 2 * wish.slab  # finished floor of the toilet
        under = zero - sunk
        slab = Polygon([(x, zero), (x, zero - wish.slab), (x + wall, zero - wish.slab),
                        (x + wall, under - wish.slab), (x + wide, under - wish.slab),
                        (x + wide, under), (x + wall + 0.1, under), (x + wall + 0.1, zero)])
        d.area(slab, "A-SLAB", WALL_FILL, INK, 0.35)
        d.area(box(x + wall + 0.1, under, x + wide, zero - 0.06), "A-SLAB", "#f1ead9", SOFT, 0.13)
        d.area(Polygon([(x + wall + 0.1, zero - 0.015), (x + wide, zero - 0.028),
                        (x + wide, zero - 0.06), (x + wall + 0.1, zero - 0.06)]), "A-TILE",
               "#aebccd", INK, 0.18)
        d.line([(x + wall + 0.11, zero - 0.06), (x + wall + 0.11, under + 0.01),
                (x + wide, under + 0.01)], "A-SLAB", "#b3261e", 0.35, dash=True)
        edge = x + wide
        rows = [(zero - 0.04, "Tile on bed, slope 1:100 to trap", SOFT),
                (under + sunk / 2, "Light filling", SOFT),
                (under + 0.01, "Waterproofing", "#b3261e"),
                (under - wish.slab / 2, "RCC slab, by the engineer", SOFT)]
        for n, (z, text, color) in enumerate(rows):
            at = zero + d.mm(3) - n * d.mm(3.6)
            d.line([(edge - 0.08, z), (edge + d.mm(3), at), (edge + d.mm(5), at)], "TEXT", color,
                   0.13)
            d.text((edge + d.mm(5.6), at), text, "TEXT", 1.8, color=color, align="left")
        if sunk > 0.05:
            d.dim((x, zero - sunk), (x, zero), d.mm(4), size=1.9)

    return Pane("Floor build-up", wide, tall, draw, beside=36)


def _kitchen(plan: Plan, room: Room, wish: Wish) -> Drawing:
    fits, lost, own = _fits(room, wish, fitout.kitchen)
    panes = [_plan_pane(plan, room, fits), *_walls(room, fits, wish), _counter_pane(wish)]
    out = compose(room.name, panes)
    x0, y0, x1, y1 = room.shape.bounds
    area = room.shape.area
    out.check(area >= 4.995 and min(x1 - x0, y1 - y0) >= 1.795 or None,
              f"{area:.2f} sq m, {min(x1 - x0, y1 - y0):.2f} m wide",
              "NBC 2016 Part 3 advises 5 sq m and 1.8 m wide")
    glass = sum(b - a for n in range(len(room.sides)) for a, b, _ in room.cuts(n, "window"))
    out.check(True if glass else None, "It has a window" if glass else "No window was found",
              f"{STANDARD} asks for one side to the open air")
    _sizes(out, room, fits, own, lost)
    if fits and not own:
        tops = [f for f in fits if f.kind == "counter"]
        whole = shapely.union_all([f.shape for f in tops])
        out.check(True, f"{whole.area / fitout.COUNTER:.2f} m of worktop, "
                  f"{sum(1 for _ in tops)} side{'s' if len(tops) > 1 else ''}")
        spot = {f.kind: f.shape.centroid for f in fits}
        if {"sink", "hob", "fridge"} <= spot.keys():
            way = (spot["sink"].distance(spot["hob"]) + spot["hob"].distance(spot["fridge"])
                   + spot["fridge"].distance(spot["sink"]))
            out.check(True if 3 <= way <= 7.9 else None, f"Sink, hob and fridge: {way:.1f} m round",
                      "4 to 8 m is a common rule of thumb")
        if "hob" in spot:
            hob = next(f for f in fits if f.kind == "hob")
            wind = any(a < hob.b and b > hob.a for a, b, _ in room.cuts(hob.side, "window"))
            out.check(None if wind else True, "The hob is under a window: wind can blow out the "
                      "flame" if wind else "The hob is not under a window")
    out.table("Heights, m", None, [["Worktop", wish.worktop], ["Tiles up to", wish.worktop + 0.6],
                                   ["Worktop depth", fitout.COUNTER]])
    if wish.worktop > 0.8 + 1e-9:
        out.check(None, f"The worktop is {wish.worktop:.2f} m high", f"{STANDARD} advises 0.80 m")
    out.notes += [f"Worktop height and depth keep to {STANDARD}, which advises 0.75 m under a gas "
                  "hob. The hood height is the maker's to give."]
    return out


def _counter_pane(wish: Wish) -> Pane:
    top, deep = wish.worktop, fitout.COUNTER

    def draw(d: Drawing, x, y):
        w = 0.115
        d.area(box(x, y, x + w, y + 2.2), "A-WALL", WALL_FILL, INK, 0.35)
        f = x + w
        d.area(box(f, y + top, f + 0.012, y + top + 0.6), "A-TILE", "#aebccd", INK, 0.13)
        d.area(box(f, y + top - 0.04, f + deep, y + top), "A-FIXT", "#cfd8e6", INK, 0.35)
        d.line(box(f, y + 0.1, f + deep - 0.03, y + top - 0.04).exterior.coords[:-1], "A-FIXT",
               FIT, 0.25, closed=True)
        d.line(box(f, y, f + deep - 0.08, y + 0.1).exterior.coords[:-1], "A-FIXT", FIT, 0.18,
               closed=True)
        d.line([(f, y + 0.45), (f + deep - 0.03, y + 0.45)], "A-FIXT", FIT, 0.13)
        d.line(box(f, y + 1.45, f + 0.32, y + 2.1).exterior.coords[:-1], "A-FIXT", FIT, 0.25,
               closed=True)
        d.line([(x, y), (f + 1.0, y)], "A-ELEV", INK, 0.5)
        d.dim((f + deep, y), (f + deep, y + top), -d.mm(5), size=1.9)
        d.dim((f, y), (f + deep, y), -d.mm(4), size=1.9)
        d.dim((f + 0.32, y + top), (f + 0.32, y + 1.45), -d.mm(4), size=1.9)
        d.dim((f, y + 2.1), (f + 0.32, y + 2.1), d.mm(4), size=1.9)

    return Pane("Section through the worktop", 1.2, 2.2, draw)


# --------------------------------------------------------------------------- #
# Stairs
# --------------------------------------------------------------------------- #

RULES = {"house": (1.0, 0.25, 0.20, "CGDCR Table 13.2, houses up to 12 m high"),
         "flats": (1.2, 0.25, 0.18, "CGDCR Table 13.2, flats up to 12 m high"),
         "other": (1.5, 0.30, 0.16, "CGDCR Table 13.2, other buildings up to 25 m high")}


def stair_for(wide: float, deep: float, tall: float, use: str | tuple = "house"):
    """A stair with two flights and a landing for a stair room, as easy to climb as fits."""
    least, tread, riser = (RULES[use] if isinstance(use, str) else use)[:3]
    gap = 0.1
    flight = (wide - gap) / 2
    best = None
    for n in range(math.ceil(tall / riser - 1e-9), math.ceil(tall / 0.14) + 1):
        first = math.ceil(n / 2)
        for t in np.arange(0.30, tread - 1e-6, -0.01):
            going = (first - 1) * t
            landing = deep - going
            if landing < flight - 1e-6 or flight < least - 1e-6:
                continue
            ease = abs(2 * tall / n + t - 0.62)  # twice the riser and one tread, about 620 mm
            if best is None or ease < best[0] - 1e-9:
                best = ease, n, first, float(round(t, 3)), going
    fits = best is not None
    if not fits:
        n = math.ceil(tall / riser - 1e-9)
        first = math.ceil(n / 2)
        best = 0, n, first, tread, (first - 1) * tread
    _, n, first, t, going = best
    y0 = max(deep - flight - going, 0.0)  # the landing as deep as the flight, the rest in front
    up = [((0.0, y0 + i * t), (flight, y0 + i * t)) for i in range(first)]
    end = y0 + going
    down = [((flight + gap, end - i * t), (wide, end - i * t)) for i in range(n - first)]
    stair = fittings.Stair([fittings.Flight(up, True, 1), fittings.Flight(down, True, 1)],
                           [box(0, end, wide, max(deep, end + flight))], "up")
    return stair, fits


def _measure(stair) -> tuple[float, float, float]:
    """Smallest width, smallest and largest tread."""
    treads = [np.hypot(*(np.mean(b, axis=0) - np.mean(a, axis=0)))
              for f in stair.flights for a, b in zip(f.lines, f.lines[1:])]
    return min(f.width for f in stair.flights), min(treads, default=0), max(treads, default=0)


def stair_sheet(plan: Plan, stair, name: str, wish: Wish, fits: bool = True) -> Drawing:
    n, tall = stair.risers, wish.tall
    rise = tall / n
    wide, low, high = _measure(stair)
    whole = stair.area.envelope.buffer(0.3, join_style="mitre")
    x0, y0, x1, y1 = whole.bounds

    def above(d: Drawing, x, y):
        ox, oy = x - x0, y - y0

        def put(s):
            return _shift(s, ox, oy)

        near = plan.walls.intersection(whole)
        if not near.is_empty:
            d.area(put(near), "A-WALL", WALL_FILL, INK, 0.35)
            _openings(d, [o for o in plan.openings if o.shape.intersects(whole)], put, whole)
        for p in stair.landings:
            d.line(put(p).exterior.coords[:-1], "A-STRS", INK, 0.25, closed=True)
        count, middle = 1, []
        for f in stair.flights:
            for k, (a, b) in enumerate(f.lines):
                d.line([np.add(a, (ox, oy)), np.add(b, (ox, oy))], "A-STRS", INK, 0.25)
                m = np.mean([a, b], axis=0)
                back = np.array(a) + (np.array(b) - a) * 0.8
                d.text(back + f.way * min(low or 0.25, 0.3) * 0.45 + (ox, oy), str(count), "TEXT",
                       1.5, color=SOFT)
                count += 1
                if k in (0, len(f.lines) - 1):
                    middle.append(m + (ox, oy))
        if len(middle) > 1:
            d.line(middle, "A-STRS", "#b3261e", 0.18)
            _arrow(d, middle[-2], middle[-1], "A-STRS", "#b3261e")
            d.text(middle[0] - stair.flights[0].way * d.mm(3), "UP", "TEXT", 2.2, color="#b3261e")
        f = stair.flights[0]
        a, b = (np.add(q, (ox, oy)) for q in f.lines[0])
        side = np.array([-(b - a)[1], (b - a)[0]])
        d.dim(a, b, math.copysign(d.mm(11), -(side @ f.way)), size=1.9)
        middle = np.array(stair.area.centroid.coords[0])
        end = max((0, 1), key=lambda e: np.hypot(*(np.array(f.lines[0][e]) - middle)))
        a, b = (np.add(f.lines[i][end], (ox, oy)) for i in (0, -1))
        if len(f.lines) > 2:
            side = np.array([-(b - a)[1], (b - a)[0]])
            out = np.array(f.lines[0][end]) - f.lines[0][1 - end]
            d.dim(a, b, math.copysign(0.35 + d.mm(4), side @ out), size=1.9, text=(
                f"{len(f.lines) - 1} x {np.hypot(*(b - a)) / (len(f.lines) - 1) * 1000:.0f} = "
                f"{np.hypot(*(b - a)):.2f}"))

    long, up = _profile(stair, rise, wish)
    s0, s1 = long
    panes = [Pane("Plan", x1 - x0, y1 - y0, above),
             Pane("Section", s1 - s0, tall + 1.0 + wish.slab, up)]
    out = compose(name, panes)
    least, tread, most, source = RULES[wish.use]
    if rise > fittings.RISER[1]:
        out.check(None, f"The plan shows {n} steps, too few to climb {tall:.2f} m",
                  "The rest is on the plan of the next floor, or the floor height is different")
    else:
        out.check(rise <= most + 5e-4, f"{n} risers of {rise * 1000:.1f} mm for {tall:.2f} m",
                  f"At most {most * 1000:.0f} mm: {source}")
    out.check(low >= tread - 0.004, f"Treads of {low * 1000:.0f} mm" + (
        f" to {high * 1000:.0f} mm" if high - low > 0.004 else ""),
        f"At least {tread * 1000:.0f} mm: {source}")
    out.check(wide >= least - 0.004, f"{wide:.2f} m wide", f"At least {least:.2f} m: {source}")
    if high - low > 0.01:
        out.check(None, "The treads are not all equal", "Uneven steps make people fall")
    ease = 2 * rise + low
    if rise <= fittings.RISER[1]:
        out.check(True if 0.58 <= ease <= 0.66 else None, f"Two risers and a tread: "
                  f"{ease * 1000:.0f} mm", "600 to 640 mm is easy to climb, a common rule")
    if stair.written and stair.written != n:
        out.check(None, f"{stair.written} risers are written, {n} are drawn")
    if stair.guess:
        out.check(None, "The plan does not say which end is the bottom")
    if not fits:
        out.check(False, "This stair does not fit the room. It needs "
                  f"{2 * least + 0.1:.2f} m of width and about "
                  f"{(math.ceil(n / 2) - 1) * tread + least:.2f} m of depth")
    out.table("Stair", None, [
        ["Floor to floor", tall], ["Risers", n], ["Riser, mm", round(rise * 1000, 1)],
        ["Tread, mm", round(low * 1000, 1)], ["Width", round(wide, 3)],
        ["Flights", len(stair.flights)], ["Waist slab", 0.15], ["Handrail height", 1.0]])
    out.notes += ["Waist slab and handrail are usual values. The structural engineer gives the "
                  "slab and its steel."]
    return out


def _profile(stair, rise: float, wish: Wish):
    """The stair from the side: how far it reaches, and how to draw it."""
    axis = stair.flights[0].way
    all_s = [q @ axis for f in stair.flights for line in f.lines for q in np.array(line)]
    all_s += [v for p in stair.landings for v in shapely.get_coordinates(p) @ axis]
    s0, s1 = min(all_s), max(all_s)
    waist = 0.15

    def draw(d: Drawing, x, y):
        foot = y + wish.slab
        d.area(box(x - 0.2, y, x + 0.02, foot), "A-SLAB", WALL_FILL, INK, 0.25)
        z = 0.0
        shapes = []
        for n, f in enumerate(stair.flights):
            s = [float(np.mean(line, axis=0) @ axis) - s0 for line in f.lines]
            top = []
            for v in s:
                top += [(x + v, foot + z), (x + v, foot + z + rise)]
                z += rise
            way = math.copysign(1, s[-1] - s[0]) if len(s) > 1 else 1
            run = abs(s[-1] - s[0]) / max(len(s) - 1, 1) or 0.25
            drop = waist * math.hypot(run, rise) / run
            low = [(top[-1][0] + way * 0.0, top[-1][1] - rise - drop),
                   (top[0][0], max(top[0][1] - drop, foot if n == 0 else top[0][1] - drop))]
            shapes.append((n, Polygon([*top, *low]), top, way, run))
            if n < len(stair.flights) - 1:
                p = shapely.get_coordinates(stair.landings[n]) @ axis - s0
                a, b = sorted((float(p.min()), float(p.max())))
                shapes.append((n, box(x + a, foot + z - waist, x + b, foot + z), None, 1, 0))
        for n, body, top, _, _ in sorted(shapes, key=lambda q: -q[0]):  # the first flight is cut
            body = body if body.is_valid else body.buffer(0)
            d.area(body, "A-STRS", WALL_FILL if n == 0 else "#f0f2f6", INK, 0.35 if n == 0 else .2)
            if top:
                rail = [(p[0], p[1] + 1.0) for p in (top[1], top[-1])]
                d.line(rail, "A-RAIL", "#7a4fa3", 0.35)
                for p in top[1::4]:
                    t = (p[0] - rail[0][0]) / ((rail[1][0] - rail[0][0]) or 1)
                    d.line([p, (p[0], rail[0][1] + t * (rail[1][1] - rail[0][1]))], "A-RAIL",
                           "#7a4fa3", 0.13)
        end = shapes[-1][2][-1]
        beyond = 0.4 * shapes[-1][3]
        d.area(Polygon([
            end, (end[0] + beyond, end[1]), (end[0] + beyond, end[1] - wish.slab),
            (end[0], end[1] - wish.slab)]), "A-SLAB", WALL_FILL, INK, 0.25)
        d.dim((x, foot), (x, foot + wish.tall), 0.25 + d.mm(5), size=1.9,
              text=f"{stair.risers} x {rise * 1000:.1f} = {wish.tall:.2f}")
        level = 0.0
        for f in stair.flights[:-1]:
            level += len(f.lines) * rise
            d.text((x + s1 - s0 - 0.1, foot + level + d.mm(2)), f"+{level:.2f}", "TEXT", 1.9,
                   align="right")

    return (s0, s1), draw
