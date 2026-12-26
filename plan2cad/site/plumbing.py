"""Water pipes, soil and waste pipes of a floor: where they run, how thick they are, how they fall.

Fixture units, probable flow and pipe sizes: SP 35 (S&T):1987, Tables 30, 32, 52 and 53, and
6.7.5.3 (a branch falls between 1 in 50 and 1 in 10, 100 mm for a water closet, waste stacks from
75 mm). Two pipes: soil from the closets, waste from everything else.
"""

import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, box
from shapely.ops import substring

from ..model import DrawingError
from . import fitout
from .drawing import SOFT, Drawing, number
from .rooms import Fit, Plan, Room

# Units that a fitting sends into the drain, and those it asks of the water pipe. The closet has a
# cistern and an ablution tap: Table 30, and the example of appendix D for the tap.
DRAIN = {"wc": 4, "basin": 1, "shower": 2, "sink": 2}
SUPPLY = {"wc": 2, "basin": 1, "shower": 2, "sink": 2}
NAMES = {"wc": "WC", "basin": "Wash basin", "shower": "Shower", "sink": "Kitchen sink"}
# Table 32, flush tanks: units and unit rates of flow. One rate is one cubic foot a minute.
RATE = 28.316
FLOW = ((20, 2), (40, 3.3), (60, 4.3), (80, 5.1), (100, 5.7), (120, 6.4), (140, 7.1), (160, 7.6),
        (180, 8.2), (200, 8.6), (220, 9.2), (240, 9.6), (300, 11.4), (400, 14.0), (500, 16.7),
        (600, 19.4), (700, 21.4), (800, 24.1), (900, 26.1), (1000, 28.1), (1500, 36.1),
        (2000, 43.9), (2500, 51.1), (3000, 57.8))
# Table 52: millimetres; most units on a branch, on a stack of up to 3 storeys, on a taller stack,
# and from one storey of a taller stack.
STACKS = ((30, 1, 2, 2, 1), (40, 3, 4, 8, 2), (50, 6, 10, 24, 6), (65, 12, 20, 42, 9),
          (75, 20, 30, 60, 16), (100, 160, 240, 500, 90), (125, 360, 540, 1100, 200),
          (150, 620, 960, 1900, 350), (200, 1400, 2200, 3600, 600), (250, 2500, 3800, 5600, 1000),
          (300, 3900, 6000, 8400, 1500))
# Table 53: millimetres; most units on a building drain falling 1 in 100 and 1 in 50.
DRAINS = ((100, 180, 216), (150, 700, 840), (200, 1600, 1920), (250, 2900, 3500),
          (300, 4600, 5600), (375, 8300, 10000))
BORES = (15, 20, 25, 32, 40, 50, 65, 80, 100, 125, 150)
SPEED = 2.0  # metres a second in a water pipe: assumed
FALL = 50  # one in
COVER = 0.05  # metres of filling over a pipe in a sunk floor: assumed
SHARE = 1.5  # metres: two rooms whose stacks come closer than this use one
SOIL, WASTE, WATER = "#8a4b12", "#4b6b2f", "#1f6fc4"


@dataclass
class Pipe:
    kind: str  # soil, waste or water
    path: LineString
    size: int
    what: str

    @property
    def fall(self) -> float:
        return self.path.length / FALL


@dataclass
class Wet:
    room: Room
    fits: list[Fit]
    stack: "Stack | None" = None
    trap: Point | None = None
    through: Room | None = None  # an inner room drains through the floor of this one
    pipes: list[Pipe] = field(default_factory=list)


@dataclass
class Stack:
    at: Point
    place: str  # "shaft" or "outer wall"
    out: Point  # where the pipe leaves the room
    rooms: list[Wet] = field(default_factory=list)
    name: str = ""
    soil: int = 0  # units on one floor
    waste: int = 0
    supply: int = 0
    soil_size: int = 0
    waste_size: int = 0
    water_size: int = 0
    flow: float = 0.0  # litres a minute in the down pipe


def flow(units: float) -> float:
    """Litres a minute that a pipe with so many units has to bring. Below 20 units, where the table
    begins, all fittings run at once, up to the first figure of the table."""
    if units <= 20:
        return min(units, FLOW[0][1]) * RATE
    if units > FLOW[-1][0]:
        raise DrawingError("More than 3,000 fixture units on one pipe: this needs its own design.")
    for (a, p), (b, q) in zip(FLOW, FLOW[1:]):
        if units <= b:
            return (p + (units - a) / (b - a) * (q - p)) * RATE
    raise AssertionError


def bore(litres: float) -> int:
    """The smallest water pipe that brings this without running faster than ``SPEED``."""
    need = 1000 * math.sqrt(4 * litres / 60000 / math.pi / SPEED)
    for b in BORES:
        if b >= need - 1e-9:
            return b
    raise DrawingError("One water pipe would be thicker than 150 mm. Give the building more pipes.")


def branch(units: float, least: int = 0) -> int:
    return next(s[0] for s in STACKS if s[1] >= units and s[0] >= least)


def stack(units: float, floors: int, least: int) -> int:
    """Diameter for so many units on each of ``floors`` floors."""
    for size, _, low, tall, one in STACKS:
        if size >= least and (units * floors <= low if floors <= 3 else
                              units * floors <= tall and units <= one):
            return size
    raise DrawingError("One stack would be thicker than 300 mm. Give the building more stacks.")


def drain(units: float) -> tuple[int, int]:
    """Diameter of the building drain and its fall, one in."""
    for size, flat, steep in DRAINS:
        if units <= flat:
            return size, 100
        if units <= steep:
            return size, 50
    raise DrawingError("Too much for one building drain: this needs its own design.")


def fittings(room: Room) -> list[Fit]:
    if room.kind not in ("toilet", "kitchen"):
        return []
    own = fitout.drawn(room)
    made = (fitout.kitchen(room) if room.kind == "kitchen" else fitout.toilet(room))[0]
    kinds = {f.kind for f in own}
    # What the plan shows stands. The rest is only a proposal where the plan shows nothing.
    fits = own if kinds & set(DRAIN) else made
    return [f for f in fits if f.kind in DRAIN]


def _middle(room: Room, f: Fit) -> tuple[np.ndarray, np.ndarray]:
    p, d, _ = room.sides[f.side]
    return p + d * (f.a + f.b) / 2, np.array([-d[1], d[0]])


def _solid(plan: Plan):
    """All that is not outside. Openings are walls here."""
    whole = shapely.union_all([plan.filled, *(r.shape for r in plan.rooms)])
    whole = whole.buffer(0.03, join_style="mitre").buffer(-0.03, join_style="mitre")
    shapely.prepare(whole)
    return whole


def _any(test, shapes: list, near, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Which points lie in one of the shapes. Only shapes that come near are asked."""
    out = np.zeros(x.shape, bool)
    for s in shapes:
        if s.intersects(near):
            out |= test(s, x, y)
    return out


def _places(plan: Plan, solid, room: Room,
            goal: np.ndarray) -> list[tuple[float, str, Point, Point]]:
    """Where a stack can stand beside this room: how far, where, and where the pipe goes out."""
    out = []
    shafts = [r.shape for r in plan.rooms if r.kind == "shaft"]
    others = [r.shape for r in plan.rooms if r is not room and r.kind != "shaft"]
    deeps = np.arange(0.05, 0.75, 0.05)
    for n, (p, d, length) in enumerate(room.sides):
        away = np.array([d[1], -d[0]])
        cut = [(a - 0.12, b + 0.12) for a, b, _ in room.cuts(n)]
        ts = [t for t in np.arange(0.12, length - 0.1, 0.1) if not any(a < t < b for a, b in cut)]
        if not ts:
            continue
        # All points behind this side at once; then each line is followed outward from the wall.
        starts = p + d * np.array(ts)[:, None]
        at = starts[:, None] + away * deeps[None, :, None]
        strip = shapely.MultiPoint(at.reshape(-1, 2)).envelope.buffer(0.01)
        x, y = at[..., 0], at[..., 1]
        in_shaft = _any(shapely.contains_xy, shafts, strip, x, y)
        in_other = _any(shapely.contains_xy, others, strip, x, y)
        free = ~shapely.intersects_xy(solid, x, y)
        first = np.argmax(in_shaft | free | in_other, axis=1)
        for i, (q, k) in enumerate(zip(starts, first)):
            far = float(np.hypot(*(q - goal)))
            if in_shaft[i, k]:
                out.append((far - 1.0, "shaft", Point(q + away * (deeps[k] + 0.05)), Point(q)))
            elif free[i, k]:
                spot = Point(q + away * (deeps[k] + 0.07))
                if not solid.covers(spot):
                    out.append((far, "outer wall", spot, Point(q)))
    return sorted(out, key=lambda s: s[0])


def _bend(room: Room, a: np.ndarray, b: np.ndarray) -> list:
    """From a to b with at most one right angle, inside the room where that can be."""
    d = room.sides[0][1]
    u = d * ((b - a) @ d)
    inside = room.shape.buffer(0.02)
    if min(np.hypot(*u), np.hypot(*(b - a - u))) < 0.03:
        return [a, b]
    for middle in (a + u, b - u):
        if inside.covers(LineString([a, middle, b])):
            return [a, middle, b]
    return [a, b]


def _along(room: Room, entry: Point, goals: list[Point]) -> tuple[LineString | None, bool]:
    """One water pipe along the walls from the entry past all fittings; and if it passes a door."""
    ring = shapely.geometry.polygon.orient(room.shape.simplify(0.03)).exterior
    whole = ring.length
    marks = sorted({round(ring.project(p), 4) for p in (entry, *goals)})
    if len(marks) < 2:
        return None, False
    doors = [ring.project(o.shape.centroid) for o in room.openings if o.kind == "door"]
    best = None
    for i, a in enumerate(marks):  # the stretch from mark i to the next one stays free
        b = marks[(i + 1) % len(marks)]
        gap = (b - a) % whole or whole
        passed = sum(not (t - a) % whole < gap for t in doors)
        if best is None or (passed, whole - gap) < best[:2]:
            best = passed, whole - gap, b, a
    passed, _, start, end = best
    if start <= end:
        line = substring(ring, start, end)
    else:
        line = LineString([*substring(ring, start, whole).coords,
                           *substring(ring, 0, end).coords[1:]])
    return line, passed > 0


def solve(plan: Plan, floors: int = 1) -> tuple[list[Wet], list[Stack], list[str]]:
    if isinstance(floors, bool) or not 1 <= floors <= 60:
        raise DrawingError("Floors: type a number from 1 to 60.")
    wets, stacks, open_ = [], [], []
    solid = _solid(plan)
    for room in plan.rooms:
        fits = fittings(room)
        if not fits:
            continue
        w = Wet(room, fits)
        lead = next((f for f in fits if f.kind == "wc"), fits[0])
        goal, _ = _middle(room, lead)
        spots = _places(plan, solid, room, goal)
        if not spots:
            open_.append(room.name)
            wets.append(w)
            continue
        cost, place, at, out = spots[0]
        for s in stacks:  # one that stands there already, where this room can reach it
            near = min(spots, key=lambda q: q[2].distance(s.at))
            if near[2].distance(s.at) <= SHARE and near[0] <= cost + 2:
                w.stack, out = s, near[3]
                break
        else:
            w.stack = Stack(at, place, out)
            stacks.append(w.stack)
        w.stack.rooms.append(w)
        _pipes(w, np.array(out.coords[0]), [np.array(w.stack.at.coords[0])])
        wets.append(w)
    for w in [w for w in wets if w.stack is None]:
        way = _through(w, [x for x in wets if x.stack and x.through is None])
        if way:
            x, out, rest = way
            w.stack, w.through = x.stack, x.room
            w.stack.rooms.append(w)
            _pipes(w, out, rest)
            open_.remove(w.room.name)
    stacks.sort(key=lambda s: (round(s.at.x, 1), round(s.at.y, 1)))
    for n, s in enumerate(stacks, 1):
        s.name = f"S{n}"
        kinds = [f.kind for w in s.rooms for f in w.fits]
        s.soil = sum(DRAIN[k] for k in kinds if k == "wc")
        s.waste = sum(DRAIN[k] for k in kinds if k != "wc")
        s.supply = sum(SUPPLY[k] for k in kinds)
        s.soil_size = stack(s.soil, floors, 100) if s.soil else 0
        s.waste_size = stack(s.waste, floors, 75) if s.waste else 0
        s.flow = flow(s.supply * floors)
        s.water_size = max(20, bore(s.flow))
    return wets, stacks, open_


def _through(w: Wet, others: list[Wet]) -> tuple | None:
    """The way of an inner room to the stack of the wet room behind one of its walls."""
    best = None
    for x in others:
        if w.room.shape.distance(x.room.shape) > 0.35:
            continue
        end = np.array(x.stack.out.coords[0])
        shared = w.room.shape.exterior.intersection(x.room.shape.buffer(0.36))
        doors = [o.shape.buffer(0.15) for o in w.room.openings]
        shared = shared.difference(shapely.union_all(doors)) if doors else shared
        parts = [p for p in shapely.get_parts(shared) if p.length > 0.25]
        for p in parts:
            for t in np.arange(0.12, p.length - 0.1, 0.1):
                q = p.interpolate(t)
                into = shapely.ops.nearest_points(x.room.shape, q)[0]
                if not 0.02 < q.distance(into) < 0.36:
                    continue
                rest = [*_bend(x.room, np.array(into.coords[0]), end),
                        np.array(x.stack.at.coords[0])]
                long = LineString([q, *rest]).length
                if best is None or long < best[0]:
                    best = long, x, np.array(q.coords[0]), rest
    return best[1:] if best else None


def _pipes(w: Wet, out: np.ndarray, rest: list[np.ndarray]) -> None:
    """``out``: where the pipes leave the room; ``rest``: their way from there to the stack."""
    room = w.room
    shower = next((f for f in w.fits if f.kind == "shower"), None)
    waste = [f for f in w.fits if f.kind in ("basin", "shower")]
    if waste and room.kind == "toilet":
        zone = (shower.shape if shower else room.shape).buffer(-0.15)
        zone = zone if not zone.is_empty else room.shape
        spot = shapely.ops.nearest_points(zone, Point(out))[0]
        w.trap = spot
    for f in w.fits:
        back, into = _middle(room, f)
        if f.kind == "wc":
            path = [*_bend(room, back + into * 0.3, out), *rest]
            w.pipes.append(Pipe("soil", LineString(path), 100, "WC"))
        elif f.kind == "sink":
            path = [*_bend(room, back + into * 0.08, out), *rest]
            w.pipes.append(Pipe("waste", LineString(path), 50, "Kitchen sink"))
        elif f.kind == "basin" and w.trap is not None:
            goal = np.array(w.trap.coords[0])
            w.pipes.append(Pipe("waste", LineString(_bend(room, back + into * 0.08, goal)), 32,
                                "Wash basin"))
    if w.trap is not None:
        units = sum(DRAIN[f.kind] for f in waste)
        path = [*_bend(room, np.array(w.trap.coords[0]), out), *rest]
        w.pipes.append(Pipe("waste", LineString(path), branch(units, 75), "Floor trap"))
    line, _ = _along(room, Point(out), [Point(_middle(room, f)[0]) for f in w.fits])
    if line is not None:
        units = sum(SUPPLY[f.kind] for f in w.fits)
        size = max(15, bore(flow(units)))
        w.pipes.append(Pipe("water", line, size, "Cold water"))
        if len(rest) > 1:  # on its way through the room between
            w.pipes.append(Pipe("water", LineString([out, *rest]), size,
                                "Cold water, to the stack"))


def sheet(plan: Plan, compose, pane, floors: int = 1, sunk: float = 0.3) -> Drawing | None:
    wets, stacks, open_ = solve(plan, floors)
    if not wets:
        return None
    x0, y0, x1, y1 = plan.filled.bounds
    ends = [s.at for s in stacks] + [o.swing for o in plan.openings if o.swing is not None]
    if ends:
        a0, b0, a1, b1 = shapely.union_all(ends).buffer(0.3).bounds
        x0, y0, x1, y1 = min(x0, a0), min(y0, b0), max(x1, a1), max(y1, b1)

    def draw(d: Drawing, x, y):
        from .details import _openings

        shift = np.array([x - x0, y - y0])

        def put(s):
            return shapely.affinity.translate(s, *shift)

        d.area(put(plan.walls), "A-WALL", "#e3e6eb", "#8b95a1", 0.18)
        _openings(d, plan.openings, put)
        for w in wets:
            for f in w.fits:
                d.area(put(f.shape), "A-FIXT", "#ffffff", "#7d8896", 0.18)
            c = np.array(w.room.shape.representative_point().coords[0]) + shift
            d.text(c, w.room.name.upper(), "TEXT", 1.8, color=SOFT, halo=True)
            for p in w.pipes:
                color, layer, wide = {"soil": (SOIL, "P-SOIL", 0.6), "waste": (
                    WASTE, "P-WSTE", 0.45), "water": (WATER, "P-WATR", 0.35)}[p.kind]
                line = put(p.path)
                if p.kind == "water":  # beside the wall, so that it can be seen
                    line = put(p.path.intersection(w.room.shape.buffer(1)))
                d.line(line.coords, layer, color, wide, dash=p.kind == "water")
            if w.trap is not None:
                q = np.array(w.trap.coords[0]) + shift
                r = d.mm(1.1)
                d.area(box(q[0] - r, q[1] - r, q[0] + r, q[1] + r), "P-WSTE", "#ffffff", WASTE, 0.3)
        for s in stacks:
            q, r = np.array(s.at.coords[0]) + shift, d.mm(1.3)
            d.area(Point(q).buffer(r, 8), "P-STCK", "#ffffff", SOIL if s.soil else WASTE, 0.5)
            way = np.array(s.at.coords[0]) - np.array(s.out.coords[0])
            d.text(q + 2.6 * r * way / max(np.hypot(*way), 1e-9), s.name, "P-STCK", 2.4,
                   color=SOIL, bold=True, halo=True)

    out = compose("Water and drainage layout", [pane(
        "Soil brown, waste green, cold water blue and dashed", x1 - x0, y1 - y0, draw)], (9., 8.))
    out.colors = out.colors | {"P-SOIL": 34, "P-WSTE": 74, "P-WATR": 5, "P-STCK": 34}
    _judge(out, wets, stacks, open_, sunk)
    _tables(out, wets, stacks, floors)
    out.notes += ["Pipe sizes follow the fixture units of SP 35:1987. Two stacks: soil from the "
                  "closets, waste from the rest. The stack goes up past the roof as its vent.",
                  f"Assumed: water runs at most {SPEED:g} m/s in a pipe, every branch falls 1 in "
                  f"{FALL}, and {COVER * 1000:.0f} mm of filling cover a pipe in the sunk floor.",
                  "Pressure at the taps, hot water, traps, clean-outs and vents of long branches "
                  "are not worked out. A licensed plumber or public health engineer must check "
                  "this sheet before work starts."]
    return out


def _judge(out: Drawing, wets, stacks, open_, sunk) -> None:
    if open_:
        out.check(False, f"No outer wall or shaft beside {', '.join(open_[:6])}",
                  "A stack needs a shaft or an outer wall. This room has no pipes on the sheet")
    inner = [f"{w.room.name} drains through the floor of {w.through.name}" for w in wets
             if w.through]
    if inner:
        out.check(None, "; ".join(inner[:4]), "It has no shaft or outer wall of its own. Look "
                  "whether the floor allows it, or give it a shaft")
    if stacks:
        out.check(True, f"{len(stacks)} {'place' if len(stacks) == 1 else 'places'} for stacks, "
                  "each at a shaft or an outer wall")
    deep = []
    for w in wets:
        need = max((p.size / 1000 + p.fall + COVER for p in w.pipes if p.kind != "water"
                    and p.what != "Kitchen sink"), default=0)
        if need > sunk + 1e-9 and w.room.kind == "toilet":
            deep.append((w.room.name, need))
    baths = [w for w in wets if w.room.kind == "toilet" and w.pipes]
    if baths:
        out.check(not deep, f"The pipes fit into a floor that lies {sunk * 1000:.0f} mm lower"
                  if not deep else "The pipes need a deeper floor: " + ", ".join(
                      f"{n} {math.ceil(v * 1000 / 5) * 5} mm" for n, v in deep[:5]),
                  "SP 35:1987, 6.7.5.3: a branch falls at least 1 in 50. Or the pipes hang under "
                  "the slab")
    doors = [w.room.name for w in wets if w.stack and _passes(w)]
    if doors:
        out.check(None, f"The water pipe has to pass a door in {', '.join(doors[:5])}",
                  "Lead it over the door or under the floor")


def _passes(w: Wet) -> bool:
    out = w.room.shape.exterior.interpolate(w.room.shape.exterior.project(
        shapely.ops.nearest_points(w.room.shape, w.stack.out)[0]))
    return _along(w.room, out, [Point(_middle(w.room, f)[0]) for f in w.fits])[1]


def _tables(out: Drawing, wets, stacks, floors: int) -> None:
    count = {k: sum(f.kind == k for w in wets for f in w.fits) for k in DRAIN}
    out.table("Fittings on this floor", ["Fitting", "Number", "Units, drain", "Units, water"], [
        [NAMES[k], n, n * DRAIN[k], n * SUPPLY[k]] for k, n in count.items() if n])
    many = f", {floors} floors" if floors > 1 else ""
    out.table(f"Stacks{many}", ["Stack", "Rooms", "Place", "Soil, mm", "Waste, mm", "Water, mm",
                                "Water, litres a minute"], [
        [s.name, ", ".join(w.room.name for w in s.rooms), s.place, s.soil_size or "-",
         s.waste_size or "-", s.water_size, number(s.flow, 0)] for s in stacks])
    total = floors * sum(s.soil + s.waste for s in stacks)
    if total:
        size, fall = drain(total)
        out.table("Building drain", None, [["Fixture units", total], ["Pipe, mm", size],
                                           ["Falls 1 in", fall]])
    out.table("Pipes on this floor", ["Room", "From", "Size, mm", "Length, m", "Falls, mm"], [
        [w.room.name, p.what, p.size, f"{p.path.length:.2f}",
         "-" if p.kind == "water" else math.ceil(p.fall * 1000 - 1e-6)]
        for w in wets for p in w.pipes])
