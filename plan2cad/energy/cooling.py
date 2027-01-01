"""Cooling for a floor: the load of every room, split machines for it, and where their pipes run.

The load is a heat balance hour by hour (heat.py) for a day that is as hot as 1% of all hours of the
year, and for one that is as humid, by IS 7896:2023. Split machines only: no ducts and no chillers.
"""

import heapq
import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box

from ..model import DrawingError
from ..site.drawing import INK, SOFT, Drawing
from ..sun import solar
from . import envelope, heat

CITIES = json.loads((Path(__file__).parent / "cities.json").read_text(encoding="utf-8"))
TON = 3.517  # kW
SIZES = (0.8, 1.0, 1.5, 2.0)  # tons, as split machines are sold
SHARE = 0.75  # of its cooling that a split machine puts into the temperature: usual
RATED = 35.0  # degrees outside at which a machine is rated (ISO 5151, T1)
FALLS = 0.01  # of the cooling for each degree above it: assumed
LONG = 15.0  # m of pipe that makers allow without more refrigerant, about
COOLED = ("bed", "living", "work")
PEOPLE = {"bed": 2, "living": 4, "work": 2}  # at least; a place of work has one for each 8 sq m
SEAT = 8.0
DRY, WET = 75.0, 55.0  # W of a person who sits
LAMPS = {"bed": 5.0, "living": 5.0, "work": 9.0}  # W/sq m
THINGS = {"bed": 50.0, "living": 150.0, "work": 0.0}  # W
DESK = 10.0  # W/sq m of computers at work
# The hours that a room is used and cooled: assumed. The first of them cools it down.
USED = {"bed": (21, 7), "living": (11, 23), "work": (9, 19)}
FRESH = 2.5, 0.3  # litres a second for a person and for a sq m at work (ASHRAE 62.1, offices)
COOLER = 3.0  # degrees that a room without a machine stays under the air outside: assumed
# kg/cu m and J/(kg K) for the W/(m K) of the lists in envelope.py: ENS 2021, table 7.
STORE = {0.721: (1762, 840), 0.98: (1920, 800), 0.856: (1650, 930), 0.631: (1520, 650),
         0.184: (642, 1240), 1.411: (2349, 300), 1.58: (2288, 880), 0.035: (24, 1340),
         0.719: (1648, 920), 0.798: (1892, 880), 0.73: (1646, 880), 0.519: (1622, 880),
         0.144: (720, 1680)}
SLAB = ((0.075, 1.58), (0.012, 0.721))  # half of a floor slab: the other half serves the next floor
THIN = ((0.012, 0.721), (0.115, 0.98), (0.012, 0.721))  # a wall between two rooms
HOT = ("21 April", 111), ("21 May", 141), ("21 June", 172), ("21 July", 202)
HUMID = ("21 June", 172), ("21 July", 202), ("21 August", 233), ("21 September", 264), \
    ("21 October", 294)
DAMP = 0.6  # the days of the rains swing this share of the dry ones: assumed
GOOD, WARN = "#1f8a4c", "#c8584a"
_TONES = ("#d6e6ea", "#b3d3dc", "#f0dca6", "#e9b47c", "#dc8a6c")


@dataclass(frozen=True)
class Wish:
    city: str = "Ahmedabad"
    north: float = 0.0
    wall: str = "brick230"
    roof: str = "lime"
    top: bool = True  # the roof lies over this floor
    shgc: float = 0.80
    u: float = 5.8
    tall: float = 3.0
    slab: float = 0.15
    sill: float = 0.9
    head: float = 2.1
    chajja: float = 0.6
    inside: float = 25.0
    damp: float = 55.0  # % relative humidity inside
    leak: float = 0.5  # air changes an hour
    swing: float = 0.0  # degrees between the coolest and the hottest hour, 0: by the place
    people: float = 0.0  # in every cooled room, 0: by its use
    hours: str = "used"  # or "all": day and night
    spare: float = 10.0  # % that a machine is larger than the load
    rooms: tuple[str, ...] = ()  # names of the rooms to cool, () the usual ones


@dataclass
class Space:
    name: str
    kind: str
    area: float
    walls: list[tuple[str, float, float]] = field(default_factory=list)  # (out near none), way, m
    holes: list[envelope.Hole] = field(default_factory=list)
    shape: Polygon | None = None


@dataclass
class Load:
    space: Space
    dry: float  # W that change the temperature, at the peak
    wet: float  # W of moisture
    hour: int
    day: str
    parts: dict[str, float]
    need: float = 0.0  # W of a machine as rated
    tons: float = 0.0
    count: int = 1

    @property
    def total(self) -> float:
        return self.dry + self.wet


@dataclass
class Unit:
    load: Load
    at: np.ndarray  # on the wall, and the way into the room
    way: np.ndarray
    out: np.ndarray
    out_way: np.ndarray
    pipe: LineString
    length: float


# --------------------------------------------------------------------------- #
# Air
# --------------------------------------------------------------------------- #


def vapour(t: float) -> float:
    """Pressure of saturated vapour, kPa (Magnus, as in the WMO guide)."""
    return 0.61121 * math.exp(17.502 * t / (t + 240.97))


def moisture(dry: float, wet: float, press: float = 101.325) -> float:
    """kg of water for a kg of dry air, from a dry and a wet bulb."""
    full = 0.622 * vapour(wet) / (press - vapour(wet))
    return max(0.0, ((2501 - 2.326 * wet) * full - 1.006 * (dry - wet)) / (
        2501 + 1.86 * dry - 4.186 * wet))


def dew(w: float, press: float = 101.325) -> float:
    p = max(press * w / (0.622 + w), 1e-4)
    x = math.log(p / 0.61121)
    return 240.97 * x / (17.502 - x)


def day(lat: float, number: int, top: float, swing: float, w: float) -> heat.Sky:
    """24 hours with a clear sky. The coolest at 5, the hottest at 15."""
    mid = np.arange(24) + 0.5
    up = np.where((mid >= 5) & (mid <= 15), (1 - np.cos(math.pi * (mid - 5) / 10)) / 2,
                  (1 + np.cos(math.pi * ((mid - 15) % 24) / 14)) / 2)
    air = top - swing * (1 - up)
    now = [solar.clear_sky(lat, number, float(h), 0) for h in mid]
    e, a = (np.radians([getattr(c.sun, k) for c in now]) for k in ("elevation", "azimuth"))
    sun = np.column_stack([np.cos(e) * np.sin(a), np.cos(e) * np.cos(a), np.sin(e)])
    # Sky as a radiator: Berdahl and Martin 1984.
    d = dew(w) / 100
    sky = (273.15 + air) * (0.711 + 0.56 * d + 0.73 * d * d) ** 0.25 - 273.15
    return heat.Sky(air, *(np.array([getattr(c, k) for c in now]) for k in ("dni", "dhi", "ghi")),
                    sun, sky, np.full(24, number))


def days(wish: Wish) -> list[tuple[str, heat.Sky, float]]:
    lat, sea, hot, with_, humid, near = CITIES[wish.city]
    swing = wish.swing or (7.5 if sea else 10.0)
    a, b = moisture(hot, with_), moisture(near, humid)
    return [(name, day(lat, n, hot, swing, a), a) for name, n in HOT] + [
        (name + ", humid", day(lat, n, near, DAMP * swing, b), b) for name, n in HUMID]


# --------------------------------------------------------------------------- #
# One room
# --------------------------------------------------------------------------- #


def _layers(rows) -> tuple[heat.Layer, ...]:
    return tuple(heat.Layer(0.05, 0.05 / k) if t == 0 else heat.Layer(t, k, *STORE[k])
                 for t, k in rows)


def room(s: Space, w: Wish) -> heat.Room:
    clear = w.tall - w.slab
    faces = []
    for far, way_, long in s.walls:
        if far == "out":
            less = sum(h.area for h in s.holes if h.outer and _close(h.bearing, way_))
            faces.append(heat.Face(max(0.05, long * clear - less), _layers(
                envelope.WALLS[w.wall][1]), way_))
        elif far == "near":
            faces.append(heat.Face(long * clear, _layers(THIN), far="near", sink=COOLER))
        elif far == "shade":
            less = sum(h.area for h in s.holes if not h.outer)
            faces.append(heat.Face(max(0.05, long * clear - less), _layers(
                envelope.WALLS[w.wall][1]), far="near"))
        else:
            faces.append(heat.Face(long * clear, _layers(THIN[1:])[:1], far="none"))
    roof = envelope.ROOFS[w.roof][1] if w.top else SLAB
    faces.append(heat.Face(s.area, _layers(roof), 0, 0, "out" if w.top else "none"))
    faces.append(heat.Face(s.area, _layers(SLAB[:1]), 0, 180, "none"))
    panes = []
    for h in s.holes:
        if h.glass <= 0:
            faces.append(heat.Face(h.area, _layers(envelope.DOOR), h.bearing,
                                   far="out" if h.outer else "near"))
        else:
            deep, drop = h.over
            panes.append(heat.Pane(h.area * h.glass, h.bearing, w.u, w.shgc if h.outer else 1e-6,
                                   h.high, deep, max(0.0, drop - h.high)))
    volume = s.area * clear
    return heat.Room(faces, panes, volume, w.leak + 3.6 * fresh(s, w) / volume, 1.14)


def _close(a: float, b: float) -> bool:
    return abs((a - b + 180) % 360 - 180) < 12


def _people(s: Space, w: Wish) -> float:
    if w.people:
        return w.people
    if s.kind == "work":
        return max(PEOPLE["work"], math.ceil(s.area / SEAT))
    return min(PEOPLE[s.kind], max(1, round(s.area / 2.5)))  # a small one does not hold four


def fresh(s: Space, w: Wish) -> float:
    """Litres a second that a fan must bring to a place of work, 0 in a home."""
    return FRESH[0] * _people(s, w) + FRESH[1] * s.area if s.kind == "work" else 0.0


def gains(s: Space, w: Wish) -> tuple[np.ndarray, np.ndarray, float]:
    """W to the air, W that radiate, and W of moisture, for 24 hours."""
    n = _people(s, w)
    hours = np.arange(24)
    lamps = s.area * LAMPS[s.kind] * np.where((hours >= 9) & (hours < 19) if s.kind == "work"
                                              else hours >= 18, 1.0, 0.0)
    things = THINGS[s.kind] + (DESK * s.area * ((hours >= 9) & (hours < 19)) if s.kind == "work"
                               else 0.0)
    return n * DRY * 0.4 + lamps * 0.5 + things * 0.7, n * DRY * 0.6 + lamps * 0.5 + things * 0.3, \
        n * WET


def _hours(s: Space, w: Wish) -> tuple[int, int]:
    return USED[s.kind] if w.hours == "used" else (0, 24)


def _worst(s: Space, w: Wish, outside) -> tuple:
    """The hour of all the days with the most heat and moisture together."""
    made = room(s, w)
    dry, glow, wet = gains(s, w)
    start, stop = _hours(s, w)
    at = np.arange(24)
    on = (at >= start) & (at < stop) if start < stop else (at >= start) | (at < stop)
    hold = np.where(on, w.inside, np.nan)
    if not on.all():
        on[start] = False  # the room has this hour to cool down
    p = w.damp / 100 * vapour(w.inside)
    keep = 0.622 * p / (101.325 - p)
    best = None
    for name, sky, water in outside:
        # kg of outside air in a second times what its water costs
        moist = made.leak * made.volume * made.dense / 3600 * max(0.0, water - keep) * 2.45e6 + wet
        cool = np.where(on, heat.run(made, sky, dry, glow, hold, before=168).cool, 0)
        h = int(np.argmax(cool))
        if best is None or cool[h] + moist > best[0] + best[1] + 1e-9:
            best = float(cool[h]), float(moist), h, name, sky
    return (*best, made, hold)


def load(s: Space, w: Wish, outside=None) -> Load:
    cool, moist, h, name, sky, made, hold = _worst(s, w, outside or days(w))
    return Load(s, cool, moist, h, name, _parts(made, sky, *gains(s, w)[:2], hold, h, cool, moist))


def _parts(made: heat.Room, sky, dry, glow, hold, h: int, cool: float, moist: float) -> dict:
    """What each thing brings at that hour: the load with it less the load without it. It is exact
    while the machine runs all day, for then everything adds up."""
    zero = np.zeros(24)

    def at(room_, sky_=sky, a=dry, b=glow):
        return float(heat.run(room_, sky_, a, b, hold, before=168).cool[h])

    sun = replace(made, panes=[replace(p, shgc=1e-9) for p in made.panes])
    parts = {"Sun through the glass": cool - at(sun),
             "People, lamps and things": cool - at(made, a=zero, b=zero),
             "Air from outside": cool - at(replace(made, leak=0.0))}
    roof = [f for f in made.faces if f.tilt < 45 and f.far == "out"]
    if roof:
        parts["Roof"] = cool - at(replace(made, faces=[
            replace(f, far="none") if f in roof else f for f in made.faces]))
    parts["Walls, doors and glass"] = cool - sum(parts.values())
    return parts | {"Moisture": moist}


def sized(got: Load, w: Wish) -> Load:
    """The machines as rated. Two or more equal ones where one is not enough."""
    hot = CITIES[w.city][2]
    less = 1 - FALLS * max(0.0, hot - RATED)
    need = max(got.total, got.dry / SHARE) / less * (1 + w.spare / 100)
    for count in range(1, 21):
        size = next((t for t in SIZES if count * t * TON * 1000 >= need), None)
        if size:
            return replace(got, need=need, tons=size, count=count)
    raise DrawingError(f"{got.space.name} needs more than 20 split machines. This tool is for "
                       "smaller rooms.")


# --------------------------------------------------------------------------- #
# The plan
# --------------------------------------------------------------------------- #


def spaces(plan, w: Wish) -> tuple[list[Space], list, list[str]]:
    """The rooms to cool with what lies behind each of their walls."""
    shell = envelope.of_plan(plan, envelope.Build(w.north, 1, w.tall, w.slab, w.sill, w.head,
                                                  w.chajja))
    names = {n.casefold() for n in w.rooms}
    chosen = [r for r in plan.rooms if (r.name.casefold() in names if names else r.kind in COOLED)
              and r.kind not in ("outside", "shaft", "stair") and r.shape.area >= 3]
    lost = [n for n in w.rooms if n.casefold() not in {r.name.casefold() for r in plan.rooms}]
    if lost:
        raise DrawingError(f"This plan has no room called {lost[0]}. It has: " + ", ".join(
            r.name for r in plan.rooms if r.kind not in ("outside", "shaft"))[:300])
    if not chosen:
        raise DrawingError("No bedroom, living room or office was found. Type the names of the "
                           "rooms to cool.")
    own = {id(r) for r in chosen}
    tree = shapely.STRtree([r.shape for r in plan.rooms])
    out, notes = [], list(shell.notes)
    for r in chosen:
        kind = r.kind if r.kind in COOLED else "living"
        s = Space(r.name, kind, r.shape.area, shape=r.shape)
        long: dict[tuple[str, int], float] = {}
        for p, d, length in r.sides:
            away = np.array([d[1], -d[0]])
            way_ = round(envelope._bearing(*away, w.north)) % 360
            n = max(1, round(length / 0.1))
            at = p + np.outer((np.arange(n) + 0.5) * length / n, d)
            what = np.array([""] * n, dtype=object)
            for deep in np.arange(0.08, 0.75, 0.05):
                spots = shapely.points(at + away * deep)
                for i, j in zip(*tree.query(spots, predicate="within"), strict=True):
                    o = plan.rooms[j]
                    if what[i] == "" and o is not r:
                        what[i] = "none" if id(o) in own else "shade" if o.kind in (
                            "outside", "shaft") else "near"
            for k in what:
                key = (k or "out", way_)
                long[key] = long.get(key, 0.0) + length / n
        s.walls = [(k, float(a), m) for (k, a), m in long.items() if m > 0.05]
        near = r.shape.buffer(0.35)
        s.holes = [h for h in shell.holes if h.name == r.name and h.at is not None
                   and near.contains(Point(h.at))]
        out.append(s)
    return out, chosen, notes


def typed(name: str, wide: float, deep: float, outer: int, glass: float, w: Wish) -> Space:
    """One room, its window in the front. ``outer``: walls to the open air, front first."""
    if not (1.5 <= wide <= 100 and 1.5 <= deep <= 100 and 1 <= outer <= 4 and 0 <= glass <= 0.95):
        raise DrawingError("Check the size of the room, its outer walls and the share of glass.")
    s = Space(name, {"Bedroom": "bed", "Office": "work"}.get(name, "living"), wide * deep,
              shape=box(0, 0, wide, deep))
    ring = ((0, -1, wide), (1, 0, deep), (-1, 0, deep), (0, 1, wide))
    for n, (x, y, long) in enumerate(ring):
        s.walls.append(("out" if n < outer else "none", envelope._bearing(x, y, w.north), long))
    if glass:
        high = w.head - w.sill
        s.holes.append(envelope.Hole(s.walls[0][1], glass * wide * (w.tall - w.slab) / high, high,
                                     over=(w.chajja, high), name=name, at=(wide / 2, 0.0)))
    return s


def _checked(w: Wish) -> None:
    if w.city not in CITIES or w.wall not in envelope.WALLS or w.roof not in envelope.ROOFS:
        raise DrawingError("Choose the city, the walls and the roof from the lists.")
    for name, v, low, high in (
            ("North", w.north, -360, 360), ("The SHGC", w.shgc, 0.01, 1), ("The U value", w.u, 0.5,
                                                                           6.5),
            ("The height of a floor", w.tall, 2.4, 8), ("The sunshade", w.chajja, 0, 5),
            ("The temperature inside", w.inside, 18, 30), ("The humidity", w.damp, 30, 70),
            ("The air changes", w.leak, 0, 20), ("The swing", w.swing, 0, 25),
            ("People", w.people, 0, 500), ("The reserve", w.spare, 0, 100)):
        if not math.isfinite(v) or not low <= v <= high:
            raise DrawingError(f"{name} must be between {low:g} and {high:g}.")
    if not w.sill + 0.1 < w.head <= w.tall - w.slab:
        raise DrawingError("The top of the windows must lie above the sill and below the ceiling.")
    if w.hours not in ("used", "all"):
        raise DrawingError("Choose the hours from the list.")


def solve(rooms: list[Space], w: Wish) -> list[Load]:
    _checked(w)
    outside = days(w)
    return [sized(load(s, w, outside), w) for s in rooms]


# --------------------------------------------------------------------------- #
# Machines and pipes
# --------------------------------------------------------------------------- #

CELL = 0.2
BIG = 20_000  # sq m: on a larger sheet only machines beside an outer wall get their pipe


def place(plan, loads: list[Load], chosen: list) -> tuple[list[Unit], list[str]]:
    """Every machine on a wall, its other half on the nearest outer wall without a window."""
    inside = [r.shape for r in plan.rooms if r.kind not in ("outside", "shaft")]
    body = shapely.union_all([plan.filled, *inside]).buffer(0.1, join_style="mitre").buffer(
        -0.1, join_style="mitre")
    outs = _outer(plan, body)
    done, missing, taken = [], [], []
    grid = None
    for got, r in zip(loads, chosen, strict=True):
        spots = _walls(r)
        for _ in range(got.count):
            best = None
            free = _clear(spots, [u.at for u in done], 1.3)
            far = _clear(outs, taken, 1.05)
            if not free or not far:
                missing.append(r.name)
                break
            f, g = (np.array([v[0] for v in k]) for k in (free, far))
            apart = np.hypot(*(f[:, None] - g[None]).transpose(2, 0, 1))
            i, j = np.unravel_index(np.argmin(apart + np.array([s[2] for s in free])[:, None]),
                                    apart.shape)
            if apart[i, j] < 2.5:  # through the wall and along it
                a, b = free[i], far[j]
                best = a, b, LineString([a[0], b[0]])
            else:
                x0, y0, x1, y1 = body.bounds
                if (x1 - x0) * (y1 - y0) < BIG:
                    grid = grid or _Grid(body, inside)
                    best = grid.way(free, far)
            if best is None:
                missing.append(r.name)
                break
            (at, way_, _), (out, out_way), line = best
            taken.append(out)
            # Down from the machine at 2.3 m and up again to the one outside, about.
            done.append(Unit(got, at, way_, out, out_way, line, line.length + 1.5))
    return done, missing


def _clear(spots: list, used: list, apart: float) -> list:
    """The places that are not too near to one that is taken."""
    if not spots or not used:
        return spots
    at, had = np.array([s[0] for s in spots]), np.array(used)
    near = np.hypot(*(at[:, None] - had[None]).transpose(2, 0, 1)).min(axis=1)
    return [s for s, v in zip(spots, near, strict=True) if v > apart]


def _walls(r) -> list[tuple[np.ndarray, np.ndarray, float]]:
    """Places for a machine of 1 m, high on a wall. Over a door is the last choice."""
    out = []
    for n, (p, d, length) in enumerate(r.sides):
        if length < 1.15:
            continue
        doors = r.cuts(n, "door")
        for t in np.arange(0.575, length - 0.57, 0.1):
            over = any(a - 0.5 < t < b + 0.5 for a, b, _ in doors)
            out.append((p + d * t, np.array([-d[1], d[0]]), 3.0 if over else 0.0))
    return out


def _outer(plan, body) -> list[tuple[np.ndarray, np.ndarray]]:
    """Places for the outer halves: along the outside, clear of windows and doors."""
    holes = shapely.union_all([o.shape.buffer(0.45) for o in plan.openings]) if plan.openings \
        else Polygon()
    shafts = shapely.union_all([r.shape for r in plan.rooms if r.kind == "shaft"] or [Polygon()])
    shapely.prepare(body)
    out = []
    for part in shapely.get_parts(body):
        ring = shapely.geometry.polygon.orient(Polygon(part.exterior).simplify(0.03))
        p = np.array(ring.exterior.coords)
        for a, b in zip(p, p[1:]):
            long = float(np.hypot(*(b - a)))
            if long < 1:
                continue
            d = (b - a) / long
            away = np.array([d[1], -d[0]])
            for t in np.arange(0.5, long - 0.49, 0.2):
                at = a + d * t
                seat = Polygon([at - d * 0.45 + away * 0.05, at + d * 0.45 + away * 0.05,
                                at + d * 0.45 + away * 0.4, at - d * 0.45 + away * 0.4])
                if not (holes.intersects(Point(at)) or body.intersects(seat)
                        or shafts.intersects(seat)):
                    out.append((at, away))
    return out


class _Grid:
    """Ways for pipes under the ceiling: best along a wall, through as few walls as can be."""

    def __init__(self, body, rooms):
        x0, y0, x1, y1 = body.bounds
        self.x0, self.y0 = x0, y0
        self.n = int((x1 - x0) / CELL) + 2, int((y1 - y0) / CELL) + 2
        x, y = np.meshgrid(x0 + CELL * np.arange(self.n[0]), y0 + CELL * np.arange(self.n[1]),
                           indexing="ij")
        pts = shapely.points(x, y)
        whole = shapely.union_all(rooms)
        middle = whole.buffer(-0.3)
        for g in (whole, body, middle):
            shapely.prepare(g)
        free = shapely.contains(whole, pts)
        edge = free & ~shapely.contains(middle, pts)
        self.cost = np.where(edge, 1.0, np.where(free, 2.5, np.where(
            shapely.contains(body, pts), 4.0, np.inf)))

    def _cell(self, p):
        return tuple(int(np.clip(round((v - o) / CELL), 0, n - 1)) for v, o, n in zip(
            p, (self.x0, self.y0), self.n))

    def _near(self, p, way_):
        for k in range(1, 6):
            c = self._cell(p + way_ * CELL * 0.6 * k)
            if np.isfinite(self.cost[c]):
                return c
        return None

    def way(self, free, far):
        begin, goal = {}, {}
        for s in free:
            c = self._near(s[0], s[1])
            if c and (c not in begin or s[2] < begin[c][2]):
                begin[c] = s
        for o in far:
            c = self._near(o[0], -o[1])
            if c:
                goal.setdefault(c, o)
        best = {c: s[2] for c, s in begin.items()}
        heap = [(v, c) for c, v in best.items()]
        heapq.heapify(heap)
        came = {}
        while heap:
            v, c = heapq.heappop(heap)
            if v > best[c]:
                continue
            if c in goal:
                c0, cells = c, [c]
                while c in came:
                    c = came[c]
                    cells.append(c)
                a, b = begin[cells[-1]], goal[c0]
                pts = [a[0], *(np.array([self.x0 + CELL * i, self.y0 + CELL * j])
                               for i, j in reversed(cells)), b[0]]
                return a, b, LineString(pts).simplify(0.12)
            for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                q = c[0] + i, c[1] + j
                if 0 <= q[0] < self.n[0] and 0 <= q[1] < self.n[1]:
                    u = v + CELL * self.cost[q]
                    if u < best.get(q, np.inf):
                        best[q], came[q] = u, c
                        heapq.heappush(heap, (u, q))
        return None


# --------------------------------------------------------------------------- #
# The sheets
# --------------------------------------------------------------------------- #


def better(rooms: list[Space], loads: list[Load], w: Wish) -> list[tuple[str, float]]:
    """Single changes to the building and the load that is left, in W, the best first."""
    now = sum(v.total for v in loads)
    tries = [("Glass that keeps the sun out (SHGC 0.3)", replace(w, shgc=0.30, u=min(w.u, 5.6)))]
    if w.chajja < 0.9:
        tries.append(("Sunshades of 0.9 m", None))
    if "aac" not in w.wall and w.wall != "brickeps":
        tries.append(("Outer walls of AAC block, 200 mm", replace(w, wall="aac200")))
    if w.top and w.roof not in ("eps50", "eps75"):
        tries.append(("50 mm of insulation on the roof", replace(w, roof="eps50")))
    out = []
    outside = days(w)
    for name, other in tries:
        here = rooms
        if other is None:
            other = w
            here = [replace(s, holes=[replace(h, over=(max(0.9, h.over[0]), h.over[1]))
                                      if h.kind == "window" and h.outer else h for h in s.holes])
                    for s in rooms]
        out.append((name, sum(sum(_worst(s, other, outside)[:2]) for s in here)))
    return sorted((v for v in out if v[1] < now - 1), key=lambda v: v[1])


def _ton(v: float) -> str:
    return f"{v:g} TR"


def draw(loads: list[Load], w: Wish, plan=None, units: list[Unit] | None = None,
         missing: list[str] | None = None, tips=(), notes=()) -> list[Drawing]:
    first = _floor(loads, w, plan, units or [], missing or [], tips, notes)
    second = _bars(loads, w)
    second.more["facts"] = first.more["facts"]
    return [first, second]


def on_plan(plan, w: Wish) -> list[Drawing]:
    _checked(w)
    found, chosen, notes = spaces(plan, w)
    loads = solve(found, w)
    units, missing = place(plan, loads, chosen)
    return draw(loads, w, plan, units, missing, better(found, loads, w), [*plan.notes[:3], *notes])


def one(name: str, wide: float, deep: float, outer: int, glass: float, w: Wish) -> list[Drawing]:
    _checked(w)
    found = [typed(name, wide, deep, outer, glass, w)]
    loads = solve(found, w)
    return draw(loads, w, tips=better(found, loads, w))


def _floor(loads, w, plan, units, missing, tips, notes) -> Drawing:
    shapes = [plan.filled, *(r.shape for r in plan.rooms)] if plan else [
        v.space.shape for v in loads]
    x0, y0, x1, y1 = shapely.union_all(shapes).bounds
    pad = max(1.2, 0.1 * max(x1 - x0, y1 - y0))
    d = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "Cooling of the floor", colors={
        "AC-INSIDE": 5, "AC-OUTSIDE": 4, "AC-PIPES": 1, "ROOM-LOAD": 3})
    own = {id(v.space.shape): v for v in loads}
    for v in loads:
        per = v.total / v.space.area
        d.area(v.space.shape, "ROOM-LOAD", _TONES[min(4, max(0, int((per - 60) / 50)))])
    if plan is not None:
        d.area(plan.walls, "WALLS", "#55605f")
        for o in plan.openings:
            d.line(o.shape.exterior.coords, "OPENINGS", "#9aa5a3", 0.2)
        for r in plan.rooms:
            if id(r.shape) not in own and r.kind != "shaft":
                d.label(r.shape, [(r.name, 1.8, False)], "ROOM-NAMES", "#8a9492")
    else:
        _one_room(d, loads[0].space)
    for v in loads:
        d.label(v.space.shape, [(v.space.name, 2.2, True), (f"{v.total / 1000:.1f} kW", 2.2, False),
                                (_machines(v), 2.2, False)], "ROOM-NAMES", INK)
    for u in units:
        d.line(u.pipe.coords, "AC-PIPES", "#c8372d", 0.4, dash=True)
        _box(d, u.at, u.way, 1.0 if u.load.tons >= 1.5 else 0.85, 0.22, "AC-INSIDE", "#2f6fb0")
        _box(d, u.out, u.out_way, 0.85, 0.35, "AC-OUTSIDE", "#3f7f93", 0.05)
    if plan is not None:
        envelope._north(d, x1 + 0.5 * pad, y1 + 0.3 * pad, 0.4 * pad, w.north)
    _judge(d, loads, w, units, missing, tips)
    _tables(d, loads, w, units, tips)
    d.notes += [*notes, *_said(w, plan is not None)]
    d.more |= {"facts": {"cooling.load": round(sum(v.total for v in loads) / 1000, 2),
                         "cooling.tons": round(sum(v.tons * v.count for v in loads), 2)}}
    return d


def _one_room(d: Drawing, s: Space) -> None:
    """The typed room: its outer walls thick, its window in the front."""
    x1, y1 = s.shape.bounds[2:]
    sides = (box(-0.23, -0.23, x1 + 0.23, 0), box(x1, -0.23, x1 + 0.23, y1 + 0.23),
             box(-0.23, -0.23, 0, y1 + 0.23), box(-0.23, y1, x1 + 0.23, y1 + 0.23))
    thin = (box(0, -0.12, x1, 0), box(x1, 0, x1 + 0.12, y1), box(-0.12, 0, 0, y1),
            box(0, y1, x1, y1 + 0.12))
    walls = [sides[n] if w[0] == "out" else thin[n] for n, w in enumerate(s.walls)]
    wide = min(x1 - 0.1, sum(h.wide for h in s.holes))
    window = box((x1 - wide) / 2, -0.23, (x1 + wide) / 2, 0) if wide else Polygon()
    for g in shapely.get_parts(shapely.union_all(walls).difference(window)):
        d.area(g, "WALLS", "#55605f")
    if wide:
        d.line(window.exterior.coords, "OPENINGS", "#9aa5a3", 0.2)


def _machines(v: Load) -> str:
    return f"{v.count} x {_ton(v.tons)}" if v.count > 1 else _ton(v.tons)


def _box(d, at, way_, wide, deep, layer, color, off=0.0) -> None:
    along = np.array([way_[1], -way_[0]]) * wide / 2
    a = at + way_ * off
    d.area(Polygon([a - along, a + along, a + along + way_ * deep, a - along + way_ * deep]), layer,
           color)


def _judge(d, loads, w, units, missing, tips) -> None:
    whole = sum(v.total for v in loads)
    count = sum(v.count for v in loads)
    d.check(True, f"{count} machine{'' if count == 1 else 's'}, "
            f"{sum(v.tons * v.count for v in loads):g} TR together, for {whole / 1000:.1f} kW",
            f"On a day of {CITIES[w.city][2]:g} degrees, by IS 7896:2023")
    for v in loads:
        per = v.total / v.space.area
        if per > 250:
            d.check(None, f"{v.space.name}: {per:.0f} W for a sq m is much", max(
                v.parts, key=v.parts.get) + " brings most. Lower that before you buy a machine")
        if v.count > 1:
            d.check(None, f"{v.space.name} needs {v.count} machines",
                    "Think of a ducted machine: this tool does not lay ducts")
    for u in units:
        if u.length > LONG:
            d.check(None, f"{u.load.space.name}: {u.length:.0f} m of pipe",
                    f"Over about {LONG:g} m most makers ask for more refrigerant. See the manual")
    for name in dict.fromkeys(missing):
        d.check(None, f"No place was found for a machine of {name}",
                "No free wall of 1.15 m inside, or none outside that a pipe reaches. Place it by "
                "hand")
    if tips:
        name, left = tips[0]
        d.check(None if 1 - left / whole > 0.1 else True,
                f"{name} would save {100 * (1 - left / whole):.0f}% of the cooling", "")


def _tables(d, loads, w, units, tips) -> None:
    pipe = {}
    for u in units:
        pipe[id(u.load)] = pipe.get(id(u.load), 0) + u.length
    d.table("Rooms", ["Room", "Sq m", "Load, kW", "W for a sq m", "Machine", "Pipe, m"], [
        [v.space.name, round(v.space.area, 1), round(v.total / 1000, 2),
         round(v.total / v.space.area), _machines(v), round(pipe[id(v)], 1) if id(v) in pipe
         else ""] for v in loads], digits=1)
    d.table("The worst hour", ["Room", "Temperature, kW", "Moisture, kW", "Day", "Hour",
                                "Fresh air, l/s"], [
        [v.space.name, round(v.dry / 1000, 2), round(v.wet / 1000, 2), v.day,
         f"{v.hour} to {v.hour + 1}", round(fresh(v.space, w), 1) or ""] for v in loads], digits=2)
    if tips:
        whole = sum(v.total for v in loads)
        d.table("What would lower it", ["Change", "Load then, kW", "Less, %"], [
            [n, round(v / 1000, 2), round(100 * (1 - v / whole))] for n, v in tips], digits=2)


_PARTS = (("Sun through the glass", "#e0a23a"), ("Roof", "#c8584a"),
          ("Walls, doors and glass", "#b98a6a"), ("Air from outside", "#7aa6a1"),
          ("Moisture", "#3f7f93"), ("People, lamps and things", "#8a7fb0"))


def _bars(loads: list[Load], w: Wish) -> Drawing:
    """Where the heat of every room comes from."""
    top = max(sum(max(0.0, x) for x in v.parts.values()) for v in loads)
    wide, high = 20.0, 1.3 * len(loads)
    d = Drawing((-7.5, -3.0, wide + 3, high + 0.8), "Where the heat comes from", graph=True,
                colors={"BARS": 3, "WORDS": 7})
    for n, v in enumerate(loads):
        y, x = high - (n + 0.5) * 1.3, 0.0
        d.text((-0.3, y), v.space.name, "WORDS", 2.5, align="right")
        for name, color in _PARTS:
            long = max(0.0, v.parts.get(name, 0.0)) / top * wide
            if long > 0.02:
                d.area(box(x, y - 0.38, x + long, y + 0.38), "BARS", color)
                x += long
        d.text((x + 0.25, y), f"{v.total / 1000:.1f} kW", "WORDS", 2.3, align="left")
    for n, (name, color) in enumerate(_PARTS):
        x, y = (n % 3) * 9.0 - 6.5, -0.9 - 0.9 * (n // 3)
        d.area(box(x, y - 0.2, x + 0.5, y + 0.2), "BARS", color)
        d.text((x + 0.75, y), name, "WORDS", 2.3, align="left", color=SOFT)
    whole = {name: sum(v.parts.get(name, 0.0) for v in loads) for name, _ in _PARTS}
    most = max(whole, key=whole.get)
    all_ = sum(whole.values())
    d.check(True, f"{most}: {100 * whole[most] / all_:.0f}% of the heat", "")
    d.table("At the worst hour, W", ["Room", "Sun", "Roof", "Walls", "Air", "Moisture", "People"], [
        [v.space.name, *(round(v.parts.get(n, 0.0)) for n, _ in _PARTS)] for v in loads])
    if w.hours != "all":
        d.notes += ["The machine rests for part of the day, so the walls bring back old "
                    "heat. The shares are then close, not exact."]
    return d


def _said(w: Wish, drawn: bool) -> list[str]:
    _, sea, hot, with_, humid, near = CITIES[w.city]
    swing = w.swing or (7.5 if sea else 10.0)
    when = ", day and night" if w.hours == "all" else "; bedrooms are cooled from 21 to 7, " \
        "living rooms from 11 to 23, offices from 9 to 19 (assumed). The first hour cools them down"
    return [
        f"{w.city}, IS 7896:2023, passed in 1% of the hours of a year: {hot:g} degrees with a wet "
        f"bulb of {with_:g}, and {near:g} degrees with {humid:g}. {swing:g} degrees between night "
        "and day" + ("" if w.swing else " (assumed)") + ", and a clear sky.",
        f"{w.inside:g} degrees and {w.damp:g}% humidity inside{when}. "
        f"{w.leak:g} air changes an hour through closed windows. A place of work gets a fan for "
        "fresh air: 2.5 litres a second for a person and 0.3 for a sq m, as in ASHRAE 62.1.",
        "Assumed: 2 people in a bedroom, 4 in a living room, one for each 8 sq m at work, 75 W "
        "and 55 W of moisture each; lamps, a TV or computers. Rooms without a machine are 3 "
        "degrees cooler than outside. Curtains are open. No other building gives shade.",
        "A machine is rated at 35 degrees outside. It was taken to lose 1% for every degree more, "
        f"and to spend 3/4 of its cooling on the temperature, and is {w.spare:g}% larger than "
        "needed. The maker's table decides.",
        *(["The pipe is measured along the plan, with 1.5 m for going up and down. The water of "
           "the machine must fall to a drain. Ask who owns the outer wall."] if drawn else []),
        "For the first size and place of split machines. An air conditioning engineer must check "
        "it before you buy."]
