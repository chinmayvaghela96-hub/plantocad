"""The rooms of a floor plan, ready for detail sheets: walls, doors, windows and what is drawn in
them. Everything is in metres and turned so that the walls run along x and y."""

import itertools
import math
import re
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box

from .. import convert, fittings, marking
from ..edit import elements
from ..model import DIMS, DOOR, TEXT, WALL, WINDOW, DrawingError, Item, item_from_dict

KINDS = (
    ("toilet", r"toilet|\bw\.?\s?c\b|bath|powder|shower|en.?suite|lavator|wash.?room|\bwash\b"),
    ("kitchen", r"kitchen|pantry"),
    ("stair", r"stair"),
    ("bed", r"bed|master|guest|kid|child|parent|son|daughter"),
    ("living", r"living|drawing|hall|dining|sitting|lounge|family|\bden\b"),
    ("passage", r"passage|lobby|corridor|foyer|entry|entrance|vestibule"),
    ("outside", r"balcon|terrace|verand|porch|otta|sit.?out|utility|yard|parking|garage"),
    ("shaft", r"duct|shaft|lift|void|o\.?t\.?s"),
    ("store", r"store|storage|pooja|puja|mandir|dress|closet|wardrobe"),
    ("work", r"office|cabin|meeting|conference|study|library|shop|reception|studio|work"),
)

# "BED ROOM 2" and "TOILET-1 (1.5 x 2.4)", but not the 3 of "BED 3.0 x 4.0".
_NUMBER = re.compile(r"^\D{2,}?[\s\-_.#]*(\d{1,2})(?!\d|\s*['\"x\u00d7*]|[.,]\d)")


@dataclass
class Opening:
    kind: str  # "door" or "window"
    shape: Polygon
    width: float
    hinge: Point | None = None
    swing: Polygon | None = None

    @property
    def heights(self) -> tuple[float, float]:
        """Sill and head above the floor, the usual ones."""
        return (0.0, 2.1) if self.kind == "door" else (0.9, 2.1) if self.width > 0.61 else \
            (1.5, 2.1)


@dataclass
class Fit:
    """A fitting with its back at a side of the room, from ``a`` to ``b`` along that side."""

    kind: str
    side: int
    a: float
    b: float
    deep: float
    shape: Polygon
    drawn: bool = False


@dataclass
class Room:
    name: str
    kind: str
    shape: Polygon
    openings: list[Opening] = field(default_factory=list)
    lines: list[LineString] = field(default_factory=list)  # what the plan shows inside
    placed: dict = field(default_factory=dict, repr=False, compare=False)  # by fitout.py
    _sides: tuple = field(default=(None, ()), repr=False, compare=False)  # of the shape beside it

    @property
    def sides(self) -> list[tuple[np.ndarray, np.ndarray, float]]:
        """Start, direction and length of every side, counter-clockwise, the room on the left."""
        if self._sides[0] is not self.shape:
            self._sides = self.shape, self._find_sides()
        return list(self._sides[1])

    def _find_sides(self) -> list[tuple[np.ndarray, np.ndarray, float]]:
        ring = shapely.geometry.polygon.orient(self.shape.simplify(0.03))
        p = np.array(ring.exterior.coords)
        out = []
        for a, b in zip(p, p[1:]):
            length = float(np.hypot(*(b - a)))
            d = (b - a) / max(length, 1e-9)
            if out and abs(out[-1][1] @ d) > 0.9998 and out[-1][1] @ d > 0:
                out[-1] = (out[-1][0], out[-1][1], out[-1][2] + length)
            else:
                out.append((a, d, length))
        if len(out) > 2 and out[-1][1] @ out[0][1] > 0.9998:
            out[0] = (out[-1][0], out[0][1], out[0][2] + out.pop()[2])
        return out

    def patch(self, side: int, a: float, b: float, deep: float, off: float = 0.0) -> Polygon:
        """A rectangle at a side, reaching into the room."""
        p, d, _ = self.sides[side]
        n = np.array([-d[1], d[0]])
        return Polygon([p + d * a + n * off, p + d * b + n * off, p + d * b + n * (off + deep),
                        p + d * a + n * (off + deep)])

    def cuts(self, side: int, kind: str = "") -> list[tuple[float, float, Opening]]:
        """The openings in one side, as stretches of it."""
        p, d, length = self.sides[side]
        strip = self.patch(side, 0, length, 0.45, -0.46)
        out = []
        for o in self.openings:
            if kind and o.kind != kind:
                continue
            part = o.shape.intersection(strip)
            if part.is_empty or part.area < 0.3 * o.shape.area:
                continue
            t = (shapely.get_coordinates(part) - p) @ d
            a, b = max(t.min(), 0.0), min(t.max(), length)
            if b - a > 0.2:
                out.append((a, b, o))
        return out


@dataclass
class Plan:
    rooms: list[Room]
    walls: object  # with the openings cut out
    filled: object
    openings: list[Opening]
    stairs: list[fittings.Stair]
    notes: list[str] = field(default_factory=list)
    units: str = "mm"
    # Where the plan lies in its drawing: a point there, units for a metre, and the turn.
    origin: tuple[float, float] = (0.0, 0.0)
    per: float = 1000.0
    turn: tuple[float, float] = (1.0, 0.0)
    flat: object = None  # the walls as they were read, not turned

    def at(self, p) -> tuple[float, float]:
        x, y = (p[0] - self.origin[0]) / self.per, (p[1] - self.origin[1]) / self.per
        c, s = self.turn
        return x * c + y * s, -x * s + y * c


def kind_of(name: str) -> str:
    return next((k for k, how in KINDS if re.search(how, name, re.I)), "room")


def read(content: bytes, name: str, page: int = 0) -> Plan:
    return of(convert.read(content, name, page))


def open_corners(items: list[Item], mm: float, most: float = 26) -> list[tuple]:
    """Wall lines that should meet in a corner and miss it by a few mm.

    Each is (gap, point, point, (item, which end), (item, which end)) in units of the drawing.
    """
    lines = [LineString(p) for i in items if i.layer in (WALL, DOOR, WINDOW) and i.kind != "text"
             for p in i.segments() if p[0] != p[1]]
    ends = [(n, e, np.array(i.pts[e], float), np.array(i.pts[1 if e == 0 else -2], float))
            for n, i in enumerate(items)
            if i.layer == WALL and i.kind == "poly" and not i.closed and not i.filled
            and len(i.pts) > 1 for e in (0, -1) if math.dist(i.pts[0], i.pts[-1]) * mm > 20]
    if len(ends) < 8:
        return []
    points = shapely.points([e[2] for e in ends])
    near = shapely.STRtree(lines).query(points, predicate="dwithin", distance=1.5 / mm)
    alone = np.bincount(near[0], minlength=len(ends)) <= 1  # only its own line
    # The other end may touch a door or a window, as at the side of an opening.
    wall = np.array([i.layer == WALL for i in items if i.layer in (WALL, DOOR, WINDOW)
                     and i.kind != "text" for p in i.segments() if p[0] != p[1]])
    free = np.flatnonzero(np.bincount(near[0][wall[near[1]]], minlength=len(ends)) <= 1)
    if not len(free):
        return []
    a, b = shapely.STRtree(points[free]).query(points[free], predicate="dwithin",
                                               distance=most / mm)
    out = []
    for m, n in zip(free[a], free[b]):
        (i, e, p, back), (j, f, q, behind) = ends[m], ends[n]
        gap = float(np.hypot(*(p - q)))
        if m >= n or i == j or gap * mm < 3 or not (alone[m] or alone[n]):
            continue
        d, c = p - back, q - behind
        size = np.hypot(*d) * np.hypot(*c)
        if size and abs(d[0] * c[1] - d[1] * c[0]) > 0.5 * size:  # in one line it is a joint
            out.append((gap, tuple(p), tuple(q), (i, e), (j, f)))
    return out


def _closed(items: list[Item], mm: float) -> list[Item]:
    """Walls with such corners closed, or a room would leak through them."""
    items = list(items)
    for _, p, q, (i, e), (j, f) in open_corners(items, mm):
        a, b = np.array(items[i].pts[1 if e == 0 else -2]), np.array(items[j].pts[
            1 if f == 0 else -2])
        d, c = np.array(p) - a, np.array(q) - b
        base = d[0] * c[1] - d[1] * c[0]
        t = ((b - a)[0] * c[1] - (b - a)[1] * c[0]) / base
        meet = tuple(float(v) for v in a + t * d)
        if max(math.dist(meet, p), math.dist(meet, q)) * mm < 60:
            for n, end in ((i, e), (j, f)):
                pts = list(items[n].pts)
                pts[end] = meet
                items[n] = replace(items[n], pts=pts)
    return items


def of(found: dict, area: int = 0) -> Plan:
    """The rooms of a drawing that was read already. ``area``: which plan of the sheet."""
    k = found["scale"]["mm_per_unit"]
    if not k:
        raise DrawingError("The size of this plan is not known. Open it in Paper or PDF to CAD "
                           "first, set one size, and bring the CAD file here.")
    items = [i if isinstance(i, Item) else item_from_dict(i) for i in found["items"]]
    if found.get("model"):
        items = elements.with_model(items, found["model"])
    elif getattr(found["items"], "model", None) is not None:
        items = found["items"]
    else:
        items = _closed(items, k)
    areas = found["areas"]
    plan, origin, near = convert.layout(items, k, areas[area]["box"] if areas else None)
    per = 1000 / k
    angle = marking._main_angle(plan.runs)
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def level(shape):
        return affinity.rotate(shape, -angle, origin=(0, 0))

    def at(p):
        x, y = (p[0] - origin[0]) / per, (p[1] - origin[1]) / per
        return x * cos + y * sin, -x * sin + y * cos

    swings, texts, lines = [], [], []
    for i in near:
        if i.kind == "text":
            if i.layer == TEXT and i.text.strip():
                texts.append((i.text.strip(), Point(at(i.text_center())), i.h))
        elif i.layer == DOOR and i.kind == "arc" and 0.4 < i.r / per < 1.6:
            swings.append((Point(at(i.c)), Polygon([at(i.c), *map(at, i.outline_points())])))
        elif i.layer not in (WALL, DOOR, WINDOW, DIMS, TEXT) and not i.outline:
            p = [at(q) for q in (*i.outline_points(), *(i.pts[:1] if i.closed else []))]
            if len(p) > 1:
                lines.append(LineString(p))
    openings = []
    for o in plan.openings:
        shape = level(o.footprint)
        hinge = swing = None
        if o.kind == "door":
            near_by = [s for s in swings if s[0].distance(shape) < 0.25 and
                       s[1].distance(shape) < 0.1]
            if near_by:
                hinge, swing = min(near_by, key=lambda s: abs(
                    math.dist(*[s[1].exterior.coords[n] for n in (0, 1)]) - o.width))
        openings.append(Opening(o.kind, shape, o.width, hinge, swing))
    filled = level(plan.filled)
    walls = filled.difference(shapely.union_all([o.shape for o in openings])) if openings \
        else filled
    tree = shapely.STRtree(lines) if lines else None
    rooms, given = [], []
    for shape in marking._rooms(plan)[0]:
        shape = level(shape)
        inside = [(t, p, h) for t, p, h in texts if shape.contains(p)]
        named = [(t, h) for t, _, h in inside if marking._ROOM_WORDS.search(t) and len(t) <= 40]
        words = max(named, key=lambda n: n[1])[0] if named else ""
        label = " ".join(re.sub(r"[\d(\[].*$", "", words).split())
        number = _NUMBER.match(words)
        given.append(int(number[1]) if number else 0)
        own = [o for o in openings if o.shape.distance(shape) < 0.05]
        drawn = [lines[n] for n in tree.query(shape.buffer(0.02), predicate="contains")] \
            if tree else []
        rooms.append(Room(label.strip(" -:,.+/&") or "Room", kind_of(label), shape, own, drawn))
    count: dict[str, int] = {}
    for room in rooms:  # two toilets are Toilet 1 and Toilet 2
        room.name = room.name.capitalize()
        count[room.name] = count.get(room.name, 0) + 1
    seen: dict[str, set[int]] = {}
    for written in (True, False):  # the numbers on the drawing first, the others around them
        for n, room in enumerate(rooms):
            used = seen.setdefault(room.name, set())
            if count.get(room.name, 0) < 2 or written and (not given[n] or given[n] in used):
                continue
            number = given[n] if written else next(k for k in itertools.count(1) if k not in used)
            used.add(number)
            room.name = f"{room.name} {number}"
    stairs = fittings.find(near, origin, per, plan.filled,
                           [o.footprint for o in plan.openings]).stairs

    def turned(stair):
        def point(p):
            return p[0] * cos + p[1] * sin, -p[0] * sin + p[1] * cos

        return fittings.Stair(
            [fittings.Flight([tuple(map(point, line)) for line in f.lines], f.known, f.head)
             for f in stair.flights], [level(p) for p in stair.landings], stair.goes, stair.guess,
            stair.written)

    notes = []
    if not found["scale"]["proven"]:
        notes.append("The size of the plan is not proven by its written sizes. Check one.")
    if len(areas) > 1:
        notes.append(f"The sheet has {len(areas)} plans. This is the largest one.")
    return Plan(rooms, walls, filled, openings, [turned(s) for s in stairs], notes,
                found["units"], origin, per, (cos, sin), plan)


def typed(kind: str, wide: float, deep: float) -> Plan:
    """One room of a given size, its door at the bottom right and its window opposite."""
    shape, t = box(0, 0, wide, deep), 0.115
    outer = box(-0.23, -0.23, wide + 0.23, deep + 0.23)
    door = {"toilet": 0.75, "kitchen": 0.9}.get(kind, 0.9)
    door = min(door, wide - 0.3)
    x = wide - 0.1 - door
    swing = Polygon([(x + door, 0), *((x + door - door * math.sin(a), door * math.cos(a))
                                      for a in np.linspace(math.pi / 2, 0, 13))])
    glass = min(0.6 if kind == "toilet" else 1.2, wide - 0.4)
    openings = [Opening("door", box(x, -0.23, x + door, 0), door, Point(x + door, 0), swing),
                Opening("window", box((wide - glass) / 2, deep, (wide + glass) / 2, deep + 0.23),
                        glass)]
    room = Room(kind.capitalize(), kind, shape, openings)
    filled = outer.difference(shape)
    walls = filled.difference(shapely.union_all([o.shape for o in openings]))
    return Plan([room], walls, filled, openings, [], [f"Walls of {round(2 * t * 1000)} mm and the "
                "places of door and window are assumed. Open your plan to use the real ones."])
