"""How much heat the outside of a home lets in, judged by India's energy code for homes.

Eco-Niwas Samhita 2018 (ECBC-R Part I, Bureau of Energy Efficiency), called ENS below: openable
windows (3.1), light through the glass (3.2), the roof (3.3), walls with windows as the RETV (3.4)
and, in the cold climate, their mean U value (3.5). The points are those of ENS 2021, section 6.4.
The edition of 2024 is out too. It could not be read, so nothing here is taken from it.
"""

import math
import re
from dataclasses import dataclass, field, replace

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

from ..model import DrawingError
from ..site import permit
from ..site.drawing import INK, Drawing, number
from . import tables

WAYS = ("North", "North-east", "East", "South-east", "South", "South-west", "West", "North-west")
# Table 9: what reaches a wall of each way, from 23.5 degrees north on and south of it.
SUN = ((0.550, 0.829, 1.155, 1.211, 1.089, 1.202, 1.143, 0.821),
       (0.659, 0.906, 1.155, 1.125, 0.966, 1.124, 1.156, 0.908))
COLD = "cold"
# Table 3 (a, b, c) and table 1 (openable windows, % of the carpet area).
CLIMATES = {
    "composite": ("Composite", (6.06, 1.85, 68.99), 12.50),
    "hot-dry": ("Hot and dry", (6.06, 1.85, 68.99), 10.00),
    "warm-humid": ("Warm and humid", (5.15, 1.31, 65.21), 16.66),
    "temperate": ("Temperate", (3.38, 0.37, 63.69), 12.50),
    COLD: ("Cold", None, 8.33),
}
LIMIT, AIM, ROOF, COLD_WALL = 15, 12, 1.2, 1.8  # W/sq m, sq m K: 3.4.2, its note, 3.3.2, 3.5.2
LIGHT = ((0.30, 0.27), (0.40, 0.20), (0.50, 0.16), (0.60, 0.13), (0.70, 0.11))  # table 2
OPENS = {"casement": 0.90, "sliding2": 0.50, "sliding3": 0.67}  # table 5
PLOT = 500  # sq m, from which the code applies (2.4); a state may choose less
# Table 4, and whether the place lies at 23.5 degrees north or above.
_TOWNS = {
    "composite": ("Bhopal Hyderabad Indore Jabalpur Nagpur Raipur Rajkot Ranchi", "Allahabad "
                  "Amritsar Chandigarh Dehradun Gorakhpur Gwalior Hissar Jaipur Jalandhar Lucknow "
                  "Ludhiana New_Delhi Patna Saharanpur"),
    "hot-dry": ("Ahmedabad Aurangabad Sholapur Surat Vadodara",
                "Barmer Bikaner Jaisalmer Jodhpur Kota"),
    "warm-humid": ("Belgaum Bhubaneshwar Chennai Chitradurga Jagdelpur Jamnagar Kochi Kolkata "
                   "Kurnool Mangaluru Mumbai Nellore Panjim Pune Ramagundam Ratnagiri "
                   "Tiruchirappalli Trivandrum Tuticorin Veraval Vishakhapatnam",
                   "Bhagalpur Dibrugarh Guwahati Imphal Jorhat Raxaul Tezpur"),
    "temperate": ("Bengaluru", ""),
    COLD: ("Udhagamandalam", "Kullu Leh Manali Shillong Srinagar Sundernagar"),
}
TOWNS = {t.replace("_", " "): (climate, bool(n)) for climate, both in _TOWNS.items()
         for n, names in enumerate(both) for t in names.split()}

# W/(m K), table 7; air layers from table 8, sq m K/W. Thickness in metres.
_PLASTER, _MORTAR, _RCC = 0.721, 0.719, 1.580
WALLS = {
    "brick230": ("Brick 230 mm, plaster on both sides", ((0.015, _PLASTER), (0.23, 0.98),
                                                         (0.012, _PLASTER))),
    "brick115": ("Brick 115 mm, plaster on both sides", ((0.015, _PLASTER), (0.115, 0.98),
                                                         (0.012, _PLASTER))),
    "flyash230": ("Fly ash brick 230 mm, plastered", ((0.015, _PLASTER), (0.23, 0.856),
                                                      (0.012, _PLASTER))),
    "hollow200": ("Hollow clay brick 200 mm, plastered", ((0.015, _PLASTER), (0.2, 0.631),
                                                          (0.012, _PLASTER))),
    "aac200": ("AAC block 200 mm, plastered", ((0.015, _PLASTER), (0.2, 0.184), (0.012, _PLASTER))),
    "aac150": ("AAC block 150 mm, plastered", ((0.015, _PLASTER), (0.15, 0.184),
                                               (0.012, _PLASTER))),
    "block200": ("Solid concrete block 200 mm, plastered", ((0.015, _PLASTER), (0.2, 1.411),
                                                            (0.012, _PLASTER))),
    "rcc150": ("Concrete wall 150 mm, plastered", ((0.15, _RCC), (0.012, _PLASTER))),
    "cavity": ("Brick 115, air 50, brick 115 mm, plastered", (
        (0.015, _PLASTER), (0.115, 0.98), (0.0, 0.18), (0.115, 0.98), (0.012, _PLASTER))),
    "brickeps": ("Brick 230 mm with 50 mm polystyrene outside", (
        (0.015, _PLASTER), (0.05, 0.035), (0.23, 0.98), (0.012, _PLASTER))),
}
ROOFS = {
    "bare": ("Concrete 150 mm, screed and plaster only", ((0.04, _MORTAR), (0.15, _RCC),
                                                          (0.012, _PLASTER))),
    "lime": ("Concrete 150 mm, lime concrete 100 mm, brick tile", (
        (0.04, 0.798), (0.1, 0.730), (0.15, _RCC), (0.012, _PLASTER))),
    "phuska": ("Concrete 150 mm, mud phuska 100 mm, brick tile", (
        (0.04, 0.798), (0.1, 0.519), (0.15, _RCC), (0.012, _PLASTER))),
    "eps50": ("Concrete 150 mm, polystyrene 50 mm, screed, tile", (
        (0.02, 0.798), (0.05, _MORTAR), (0.05, 0.035), (0.15, _RCC), (0.012, _PLASTER))),
    "eps75": ("Concrete 150 mm, polystyrene 75 mm, screed, tile", (
        (0.02, 0.798), (0.05, _MORTAR), (0.075, 0.035), (0.15, _RCC), (0.012, _PLASTER))),
}
DOOR = ((0.035, 0.144),)  # a timber door of 35 mm
# Rooms of everybody, whose walls the code leaves out (annexure 4).
_SHARED = re.compile(r"\b(stair\w*|lift|lobby|corridor|common|electric\w*|meter|refuge|fire)\b",
                     re.I)
_COVERED = re.compile(r"balcon|verand|porch|otta|sit.?out|utility|wash", re.I)
STEP = 0.1


def u_value(layers, roof: bool = False, cold: bool = False) -> float:
    """Annexure 5. A layer is (thickness in m, W/(m K)), an air layer (0, its resistance)."""
    inside = 0.13 if not roof else 0.10 if cold else 0.17
    return 1 / (inside + 0.04 + math.fsum(k if t == 0 else t / k for t, k in layers))


def way(bearing: float) -> int:
    """One of the eight ways. 22.5 degrees is still north, 22.6 is north-east (table 9)."""
    return math.ceil((round(bearing % 360, 1) - 22.5) / 45) % 8


@dataclass(frozen=True)
class Glass:
    shgc: float = 0.80  # single clear glass, as in the examples of the code
    u: float = 5.80
    light: float = 0.85


@dataclass(frozen=True)
class Wall:
    bearing: float  # where it looks, degrees clockwise from north
    area: float  # sq m with its windows, outer surface to outer surface, floor to floor


@dataclass(frozen=True)
class Hole:
    """An opening. A projection is (how deep, from its edge to the far side of the glass), in m."""
    bearing: float
    wide: float
    high: float
    glass: float = 1.0  # share of the opening
    opens: float = 0.9  # share of the opening, 0 where the code does not count it
    over: tuple[float, float] = (0.0, 1.0)
    right: tuple[float, float] = (0.0, 1.0)  # seen from inside
    left: tuple[float, float] = (0.0, 1.0)
    count: int = 1
    outer: bool = True  # False: to a shaft, which counts for air only
    name: str = ""
    kind: str = "window"
    at: tuple[float, float] | None = None

    @property
    def area(self) -> float:
        return self.wide * self.high * self.count


@dataclass(frozen=True)
class Wish:
    climate: str = "hot-dry"
    far_north: bool = False  # at 23.5 degrees north or above
    u_wall: float = 2.0
    u_roof: float = 1.0
    u_panel: float = 2.4  # doors and other parts of openings that are not glass
    glass: Glass = Glass()


@dataclass
class Found:
    wish: Wish
    rows: list[dict]  # one for each way that has walls
    area: float  # of the envelope
    glass: float
    retv: float | None  # W/sq m; None in the cold climate
    u_mean: float
    wwr: float
    wfr: float | None  # %, None without a carpet area
    parts: tuple[float, float, float]  # of the RETV: walls, glass by warmth, glass by sun
    windows: list[tuple[Hole, float, float]]  # opening, share of sun left, W that come in


def factor(pair, depth: float, drop: float, way_: int, far_north: bool) -> float:
    if depth <= 0:
        return 1.0
    row = min(int(math.floor(round(depth / drop, 2) * 10 + 1e-9)), 10)
    return pair[0 if far_north else 1][row][way_]


def shade(h: Hole, far_north: bool) -> float:
    """The share of the sun that the projections leave (annexure 7)."""
    w = way(h.bearing)
    over, right, left = (factor(t, *p, w, far_north) for t, p in (
        (tables.OVERHANG, h.over), (tables.RIGHT, h.right), (tables.LEFT, h.left)))
    return over * (1 - ((1 - right) + (1 - left)))


def _sane(name: str, v, low: float, high: float) -> None:
    if not isinstance(v, (int, float)) or not math.isfinite(v) or not low <= v <= high:
        raise DrawingError(f"{name} must lie between {low:g} and {high:g}.")


def solve(walls: list[Wall], holes: list[Hole], wish: Wish, carpet: float | None = None) -> Found:
    if wish.climate not in CLIMATES:
        raise DrawingError("Choose a climate from the list.")
    for name, v, low, high in (
            ("The U value of the wall", wish.u_wall, 0.05, 10),
            ("The U value of the roof", wish.u_roof, 0.05, 10),
            ("The U value of the doors", wish.u_panel, 0.05, 10),
            ("The U value of the glass", wish.glass.u, 0.2, 10),
            ("The SHGC of the glass", wish.glass.shgc, 0.01, 1),
            ("The light through the glass", wish.glass.light, 0.01, 1)):
        _sane(name, v, low, high)
    if carpet is not None:
        _sane("The carpet area", carpet, 1, 1e7)
    for w in walls:
        _sane("The area of a wall", w.area, 0, 1e7)
        _sane("The bearing of a wall", w.bearing, -1e4, 1e4)
    for h in holes:
        _sane("The size of an opening", min(h.wide, h.high), 0.01, 100)
        _sane("The size of an opening", max(h.wide, h.high), 0.01, 100)
        _sane("The glass of an opening", h.glass, 0, 1)
        for depth, drop in (h.over, h.right, h.left):
            _sane("The depth of a sunshade", depth, 0, 50)
            _sane("The distance of a sunshade", drop, 0.01, 100)
    area = math.fsum(w.area for w in walls)
    if area <= 0:
        raise DrawingError("No outer wall of a home was found.")
    sun = SUN[0 if wish.far_north else 1]
    coef = CLIMATES[wish.climate][1]
    a, b, c = coef or (0.0, 0.0, 0.0)
    rows, windows = [], []
    for k, name in enumerate(WAYS):
        gross = math.fsum(w.area for w in walls if way(w.bearing) == k)
        here = [h for h in holes if h.outer and way(h.bearing) == k]
        open_ = math.fsum(h.area for h in here)
        if open_ > gross + 1e-6:
            raise DrawingError(f"The openings to the {name.lower()} ({open_:.1f} sq m) are larger "
                               f"than the walls there ({gross:.1f} sq m).")
        if not gross:
            continue
        pane = math.fsum(h.area * h.glass for h in here)
        heat = 0.0
        for h in here:
            left = shade(h, wish.far_north)
            size = h.area * h.glass
            heat += size * wish.glass.shgc * left
            windows.append((h, left, sun[k] * size * (b * wish.glass.u + c * wish.glass.shgc * left)
                            + sun[k] * a * (h.area - size) * wish.u_panel))
        solid = (gross - open_) * wish.u_wall + (open_ - pane) * wish.u_panel
        rows.append({"way": k, "name": name, "area": gross, "glass": pane, "panel": open_ - pane,
                     "ua": solid + pane * wish.glass.u,
                     "parts": (a * solid * sun[k], b * pane * wish.glass.u * sun[k],
                               c * heat * sun[k])})
    parts = tuple(math.fsum(r["parts"][i] for r in rows) / area for i in range(3))
    glass = math.fsum(r["glass"] for r in rows)
    openable = math.fsum(h.area * h.opens for h in holes)
    return Found(wish, rows, area, glass, math.fsum(parts) if coef else None,
                 math.fsum(r["ua"] for r in rows) / area, glass / area,
                 100 * openable / carpet if carpet else None, parts,
                 sorted(windows, key=lambda w: -w[2]))


def points(found: Found) -> float:
    """ENS 2021, tables 11 and 12, for walls and windows. 44 is the least, 80 the most."""
    if found.retv is None:
        v = found.u_mean
        return 0.0 if round(v, 1) > COLD_WALL else 44.0 if v > COLD_WALL else \
            66.5 - 12.5 * v if v > 1.32 else min(80.0, 91.25 - 31.25 * v)
    v = found.retv
    return 0.0 if round(v) > LIMIT else 44.0 if v > LIMIT else 74 - 2 * v if v > AIM else \
        min(80.0, 110 - 5 * v)


def least_light(wwr: float) -> float | None:
    """Table 2. None: the table ends at 0.70."""
    return next((light for most, light in LIGHT if round(wwr, 2) <= most), None)


def changes(walls: list[Wall], holes: list[Hole], wish: Wish) -> list[tuple[str, float]]:
    """What one change alone would make of the RETV (or of the mean U value where it is cold)."""
    def now(ws, hs, w) -> float:
        f = solve(ws, hs, w)
        return f.u_mean if f.retv is None else f.retv

    was = now(walls, holes, wish)
    out = []
    for key in ("aac200", "brickeps"):
        if (u := u_value(WALLS[key][1])) < wish.u_wall - 0.05:
            out.append((WALLS[key][0], now(walls, holes, replace(wish, u_wall=u))))
    if any(h.glass for h in holes if h.outer):
        if wish.climate != COLD:
            if wish.glass.shgc > 0.45:
                out.append(("Glass with an SHGC of 0.40", now(
                    walls, holes, replace(wish, glass=replace(wish.glass, shgc=0.40)))))
            deep = [replace(h, over=(max(h.over[0], 0.9), h.over[1])) for h in holes]
            if deep != holes:
                out.append(("Sunshades of at least 0.9 m over every opening", now(walls, deep,
                                                                                 wish)))
            turned = [replace(w, bearing=w.bearing + 90) for w in walls], \
                [replace(h, bearing=h.bearing + 90) for h in holes]
            out.append(("The building turned by a quarter", now(*turned, wish)))
        if wish.glass.u > 3.5:
            out.append(("Double glass with a U value of 2.8", now(
                walls, holes, replace(wish, glass=replace(wish.glass, u=2.8)))))
        less = [replace(h, wide=0.8 * h.wide) if h.kind == "window" else h for h in holes]
        out.append(("Windows a fifth narrower", now(walls, less, wish)))
    return sorted(((n, v) for n, v in out if v < was - 0.005), key=lambda q: q[1])


# --------------------------------------------------------------------------- #
# The walls and openings of a plan, or of a plain block
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Build:
    """What a plan does not show."""
    north: float = 0.0  # degrees clockwise from the top of the drawing
    floors: int = 1  # all like this one
    tall: float = 3.0  # floor to floor
    slab: float = 0.15
    sill: float = 0.9
    head: float = 2.1
    chajja: float = 0.6  # over windows that have no balcony above them
    opens: str = "sliding2"
    doors: str = "auto"  # of a balcony: "glass", "solid" or by their width
    ground: bool = True  # the lowest floor stands on the ground


@dataclass
class Shell:
    walls: list[Wall]
    holes: list[Hole]
    lines: list[tuple[LineString, int]] = field(default_factory=list)  # outer walls, their way
    left_out: list[LineString] = field(default_factory=list)
    carpet: float | None = None
    unread: int = 0  # openings whose other side is not known
    lost: int = 0  # windows with no read room behind them: the real heat is higher
    windows: int = 1  # windows on the whole plan
    blank: float = 0.0  # sq m inside the outline that belong to no read room
    notes: list[str] = field(default_factory=list)


def _bearing(x: float, y: float, north: float) -> float:
    return (math.degrees(math.atan2(x, y)) - north) % 360


def _checked(b: Build) -> None:
    for name, v, low, high in (("North", b.north, -360, 360),
                               ("The height of a floor", b.tall, 2, 8),
                               ("The slab", b.slab, 0, 1), ("The sill", b.sill, 0, 5),
                               ("The top of the windows", b.head, 0.3, 8),
                               ("The sunshade", b.chajja, 0, 5), ("The floors", b.floors, 1, 100)):
        _sane(name, v, low, high)
    if b.opens not in OPENS or b.doors not in ("auto", "glass", "solid"):
        raise DrawingError("Choose the windows and doors from the list.")
    if b.head <= b.sill + 0.1 or b.head > b.tall - b.slab + 1e-9:
        raise DrawingError("The top of the windows must lie above the sill and below the ceiling.")


def of_plan(plan, b: Build) -> Shell:
    """Outer walls of the homes on a plan. Stairs, lifts, lobbies and shafts are left out."""
    _checked(b)
    if not plan.rooms:
        raise DrawingError("No closed rooms were found on this plan. Look at the walls first.")
    inside = [r for r in plan.rooms if r.kind not in ("outside", "shaft")]
    homes = [r for r in inside if r.kind != "stair" and not _SHARED.search(r.name)]
    if not homes:
        raise DrawingError("No room of a home was found on this plan.")
    porches = [r for r in plan.rooms if r.kind == "outside"]
    shafts = [r.shape for r in plan.rooms if r.kind == "shaft"]
    whole = shapely.union_all([plan.filled, *(r.shape for r in inside)])
    body = whole.buffer(0.1, join_style="mitre").buffer(-0.1, join_style="mitre")
    # Railings of balconies and garden walls are no walls of a home.
    thin = shapely.union_all([r.shape.buffer(0.45, join_style="mitre") for r in inside])
    body = body.intersection(thin)
    tree = shapely.STRtree([r.shape for r in inside])
    shell = Shell([], [])
    length = [0.0] * 8
    for part in shapely.get_parts(body):
        if part.geom_type != "Polygon" or part.area < 1:
            continue
        rings = [(part.exterior, True, False)]
        for hole in part.interiors:
            court = Polygon(hole)
            wide = 2 * shapely.maximum_inscribed_circle(court, tolerance=0.02).length
            # A court of 3 m is open to the sky, anything narrower is a duct.
            rings.append((hole, wide >= 3 and not any(s.intersects(court) for s in shafts), True))
        for ring, sky, inner in rings:
            _walk(ring, sky, inner, inside, homes, tree, b.north, shell, length)
    shell.walls = [Wall(45.0 * k, n * b.tall * b.floors) for k, n in enumerate(length) if n > 0.05]
    _holes(plan, b, body, homes, porches, shafts, shell)
    owned = {id(o) for r in plan.rooms for o in r.openings}
    panes = [o for o in plan.openings if o.kind == "window"]
    shell.windows = len(panes)
    shell.lost = sum(id(o) not in owned for o in panes)
    edge = permit.outline(plan)
    shell.blank = edge.difference(shapely.union_all([body, *(r.shape for r in plan.rooms)])
                                  .buffer(0.15)).buffer(-0.3).buffer(0.3).area / edge.area
    shell.carpet = b.floors * shapely.union_all([r.shape for r in homes]).buffer(
        0.1, join_style="mitre").buffer(-0.1, join_style="mitre").area
    return shell


def _walk(ring, sky, inner, inside, homes, tree, north, shell, length) -> None:
    """Each stretch of an outer edge belongs to the room behind it."""
    flat = shapely.geometry.polygon.orient(Polygon(ring).simplify(0.02))
    p = np.array(flat.exterior.coords)
    own = {id(r) for r in homes}
    deep = np.arange(0.05, 0.8, 0.05)
    for a, c in zip(p, p[1:]):
        long = float(np.hypot(*(c - a)))
        if long < 0.02:
            continue
        d = (c - a) / long
        # Both kinds run counter-clockwise: inside an outer edge is the house, inside that of a
        # court the court.
        out = np.array([d[1], -d[0]]) * (-1 if inner else 1)
        n = max(1, round(long / STEP))
        t = (np.arange(n) + 0.5) * long / n
        q = a + t[:, None, None] * d - deep[None, :, None] * out
        hit = tree.query(shapely.points(q.reshape(-1, 2)), predicate="within")
        first = np.full(n, -1)
        depth = np.full(n, 99)
        for where, room in zip(*hit):
            i, j = divmod(int(where), len(deep))
            if j < depth[i]:
                depth[i], first[i] = j, room
        known = np.flatnonzero(first >= 0)
        if not len(known):  # the end of a wall: with the room next to it
            near = int(tree.nearest(Point((a + c) / 2)))
            first[:] = near
        else:
            first = first[known[np.argmin(np.abs(np.arange(n)[:, None] - known[None]), axis=1)]]
        home = np.array([id(inside[i]) in own for i in first]) & sky
        k = way(_bearing(*out, north))
        length[k] += long * float(home.mean())
        edges = np.flatnonzero(np.diff(np.concatenate([[~home[0]], home, [~home[-1]]])))
        for i, j in zip(edges, edges[1:]):
            piece = LineString([a + d * long * i / n, a + d * long * j / n])
            if home[i]:
                shell.lines.append((piece, k))
            else:
                shell.left_out.append(piece)


class _Around:
    """What lies outside a wall. Everything is looked up by its box first: plans have hundreds."""

    def __init__(self, body, porches, shafts, everyone):
        self.body = body
        shapely.prepare(body)
        self.rooms = everyone
        self.room_tree = shapely.STRtree([r.shape for r in everyone])
        courts = [Polygon(r) for g in shapely.get_parts(body) if g.geom_type == "Polygon"
                  for r in g.interiors]
        narrow = [c for c in courts
                  if 2 * shapely.maximum_inscribed_circle(c, tolerance=0.02).length < 3]
        self.shafts = shapely.STRtree(shafts)
        self.ducts = shapely.STRtree([s.buffer(0.05) for s in shafts] + narrow)
        self.porches = porches
        self.porch_tree = shapely.STRtree([r.shape.buffer(0.1) for r in porches])

    def outside(self, mid, out) -> Point | None:
        """The first point within the thickness of a wall that is not part of the building."""
        spots = shapely.points(mid + np.arange(0.1, 0.9, 0.05)[:, None] * out)
        free = np.flatnonzero(~shapely.contains(self.body, spots))
        return spots[free[0]] if len(free) else None

    def behind(self, mid, out, room) -> str:
        """Where no outside was found: a shaft, another room, or nothing that was read."""
        spots = shapely.points(mid + np.arange(0.1, 0.9, 0.05)[:, None] * out)
        if self.shafts.query(spots, predicate="within").size:
            return "shaft"
        hit = self.room_tree.query(spots, predicate="within")[1]
        return "room" if any(self.rooms[i] is not room for i in hit) else ""

    def porch(self, spot: Point):
        hit = self.porch_tree.query(spot, predicate="within")
        return self.porches[int(hit.min())] if hit.size else None


def _holes(plan, b: Build, body, homes, porches, shafts, shell) -> None:
    seen = set()
    around = _Around(body, porches, shafts,
                     [r for r in plan.rooms if r.kind not in ("outside", "shaft")])
    clear = b.tall - b.slab
    for room in homes:
        for side, (p, d, _) in enumerate(room.sides):
            out = np.array([d[1], -d[0]])
            for lo, hi, o in room.cuts(side):
                if id(o) in seen:
                    continue
                mid = p + d * (lo + hi) / 2
                small = o.kind == "window" and o.width <= 0.61
                sill, head = o.heights if small or o.kind == "door" else (b.sill, b.head)
                spot = around.outside(mid, out)
                if spot is None:
                    far = around.behind(mid, out, room)
                    if far == "room" or far == "shaft" and o.kind == "door":
                        continue
                    seen.add(id(o))
                    if far:
                        shell.holes.append(_hole(o, out, b, sill, head, outer=False, name=room.name,
                                                 mid=mid, count=b.floors))
                    else:
                        shell.unread += 1
                    continue
                seen.add(id(o))
                beyond = Point(shapely.get_coordinates(spot)[0] + out * 0.1)
                if around.ducts.query(beyond, predicate="within").size:
                    if o.kind == "window":
                        shell.holes.append(_hole(o, out, b, sill, head, outer=False, name=room.name,
                                                 mid=mid, count=b.floors))
                    continue
                porch = around.porch(beyond)
                roofed = porch is not None and _COVERED.search(porch.name)
                over = (b.chajja, head - sill) if o.kind == "window" else (0.0, 1.0)
                if roofed:  # the balcony above shades it
                    ray = LineString([beyond, np.array(beyond.coords[0]) + out * 20])
                    cut = ray.intersection(porch.shape.buffer(0.1))
                    over = (round(float(cut.length) + 0.1, 2), clear - sill)
                glass, opens = 1.0, OPENS[b.opens]
                if o.kind == "door":
                    pane = b.doors == "glass" or b.doors == "auto" and o.width >= 1.2
                    glass = 1.0 if pane and porch is not None else 0.0
                    # Only doors to a balcony count for air (annexure 3).
                    opens = 0.0 if not roofed else OPENS[b.opens] if glass else OPENS["casement"]
                shell.holes.append(_hole(o, out, b, sill, head, name=room.name, mid=mid, over=over,
                                         glass=glass, opens=opens, count=b.floors))


def _hole(o, out, b: Build, sill, head, *, name, mid, count, outer=True, over=(0.0, 1.0),
          glass=1.0, opens=None) -> Hole:
    return Hole(_bearing(*out, b.north), round(o.width, 3), head - sill, glass,
                OPENS[b.opens] if opens is None else opens, over, count=count, outer=outer,
                name=name, kind=o.kind, at=(float(mid[0]), float(mid[1])))


def of_block(wide: float, deep: float, share: tuple[float, float, float, float], b: Build,
             usable: float = 0.75) -> Shell:
    """A plain block: glass as a share of its front, right, back and left. For a first idea."""
    _checked(b)
    _sane("The width", wide, 2, 500)
    _sane("The depth", deep, 2, 500)
    _sane("The carpet area", usable, 0.3, 1)
    shell = Shell([], [], carpet=usable * wide * deep * b.floors)
    ring = [(0, 0), (wide, 0), (wide, deep), (0, deep), (0, 0)]
    high = b.head - b.sill
    for (p, q), part, name in zip(zip(ring, ring[1:]), share, ("front", "right", "back", "left")):
        _sane("The share of glass", part, 0, 0.95)
        d = np.subtract(q, p)
        long = float(np.hypot(*d))
        out = np.array([d[1], -d[0]]) / long
        bearing = _bearing(*out, b.north)
        gross = long * b.tall * b.floors
        shell.walls.append(Wall(bearing, gross))
        shell.lines.append((LineString([p, q]), way(bearing)))
        if part:  # as windows of 1.5 m with the height that was typed
            count = max(1, round(part * gross / 1.5 / high))
            shell.holes.append(Hole(bearing, part * gross / count / high, high, 1.0, OPENS[b.opens],
                                    (b.chajja, high), count=count, name=name))
    return shell


# --------------------------------------------------------------------------- #
# The sheet
# --------------------------------------------------------------------------- #

_HEAT = ("#3f7f93", "#7aa6a1", "#d9b45b", "#d98a45", "#c2503c")  # from cool to hot


def _tone(v: float) -> str:
    return _HEAT[min(len(_HEAT) - 1, max(0, int(v / 6)))]


def draw(found: Found, shell: Shell, b: Build, plan=None, walls: str = "", roof: str = "",
         notes: list[str] | None = None) -> Drawing:
    w = found.wish
    lines = [g for g, _ in shell.lines] + shell.left_out
    x0, y0, x1, y1 = shapely.union_all(lines).bounds
    pad = max(1.5, 0.12 * max(x1 - x0, y1 - y0))
    d = Drawing((x0 - pad, y0 - pad, x1 + pad, y1 + pad), "Heat through walls and windows")
    gain = {r["way"]: math.fsum(r["parts"]) / r["area"] for r in found.rows}
    if plan is not None:
        d.area(plan.filled, "WALLS", "#d7dbd8")
        for r in plan.rooms:
            d.label(r.shape, [(r.name, 2.0, False)], "ROOM-NAMES", "#5d6b6a")
    for g in shell.left_out:
        d.line(g.coords, "NOT-COUNTED", "#9aa5a3", 0.25, dash=True)
    warm = w.climate != COLD
    for g, k in shell.lines:
        d.line(g.coords, "ENVELOPE", _tone(gain[k]) if warm else INK, 0.9)
    size = d.mm(2.6)
    for h, _, heat in found.windows:
        if h.at is None:
            continue
        ang = math.radians(h.bearing + b.north)
        out = np.array([math.sin(ang), math.cos(ang)])
        words = f"{heat / h.count:.0f} W" if warm else f"{h.area / h.count:.1f} sq m"
        along = np.array([out[1], -out[0]]) * h.wide / 2
        for deep in (0.0, 0.12):  # the opening itself
            d.line([np.array(h.at) + out * deep - along, np.array(h.at) + out * deep + along],
                   "OPENINGS", INK, 0.35)
        # Beside a wall a word needs the room of half its length, above it that of half its height.
        room = size * (0.5 + 0.28 * len(words) * abs(out[0]))
        spot = np.array(h.at) + out * (0.4 + room)
        d.text(spot, words,
               "HEAT", 1.8, color=_tone(heat / h.area) if warm else INK)
    _north(d, x1 + 0.55 * pad, y1 + 0.35 * pad, 0.4 * pad, b.north)
    _judge(d, found, shell)
    _tables(d, found, shell, walls, roof)
    d.notes += [*(notes or []), *shell.notes, *_said(found, b, plan is not None)]
    d.more["facts"] = {"energy.openable": round(found.wfr, 2)} if found.wfr is not None else {}
    d.more["facts"] |= {"energy.retv": round(found.retv, 2)} if warm else {
        "energy.wall_u": round(found.u_mean, 3)}
    return d


def _north(d: Drawing, x: float, y: float, r: float, north: float) -> None:
    t = math.radians(north)
    u = np.array([math.sin(t), math.cos(t)])
    v = np.array([u[1], -u[0]])
    c = np.array([x, y])
    d.area(Polygon([c + u * r, c - u * r * 0.6 + v * r * 0.4, c - u * r * 0.3,
                    c - u * r * 0.6 - v * r * 0.4]), "NORTH", INK)
    d.text(c + u * r * 1.5, "N", "NORTH", 2.6)


def _judge(d: Drawing, f: Found, shell: Shell) -> None:
    """A window that was not read lets more heat, air and light in. So with windows missing a good
    figure for heat proves nothing, nor does a bad one for air."""
    w = f.wish
    name, _, air = CLIMATES[w.climate]
    gaps = shell.lost > 0 or shell.unread > 0 or not shell.windows or shell.blank > 0.1

    def heat(ok: bool) -> bool | None:
        return None if ok and gaps else ok

    if not shell.windows:
        d.check(None, "No window was found on this plan. The figures are those of closed walls",
                "Draw the windows first")
    if shell.lost:
        d.check(None, f"{shell.lost} of {shell.windows} windows are left out, as no closed room "
                "was found behind them. The real heat is higher", "Look at the walls of the plan")
    if shell.unread:
        d.check(None, f"{shell.unread} opening{'' if shell.unread == 1 else 's'} left out: what "
                "lies on the other side could not be read", "Look at the plan")
    if shell.blank > 0.1:
        d.check(None, f"{100 * shell.blank:.0f}% of the floor belongs to no room that was read. "
                "Walls towards it are counted as outer walls", "Look at the walls of the plan")
    if f.retv is None:
        d.check(heat(round(f.u_mean, 1) <= COLD_WALL), f"Walls with windows: U value {f.u_mean:.2f}"
                f" W/sq m K. At most {COLD_WALL:g} is allowed", "ENS 2018, 3.5")
    else:
        d.check(heat(round(f.retv) <= LIMIT), f"Heat through walls and windows (RETV) {f.retv:.1f} "
                f"W/sq m. At most {LIMIT} is allowed, rounded to a whole number", "ENS 2018, 3.4")
        d.check(heat(True) if f.retv <= AIM else None, f"{AIM} W/sq m is the limit of the stricter "
                "way of ENS 2021, and the aim of the next code", "ENS 2021, 5.1.2")
    d.check(round(w.u_roof, 1) <= ROOF, f"Roof: U value {w.u_roof:.2f} W/sq m K. At most {ROOF:g} "
            "is allowed", "ENS 2018, 3.3")
    if f.wfr is not None:
        ok = round(f.wfr, 2) >= air
        d.check(ok or (None if gaps else False), f"Windows that open are {f.wfr:.2f}% of the "
                f"carpet area. {air:.2f}% is the least",
                f"ENS 2018, 3.1, {name.lower()} climate")
    need = least_light(f.wwr)
    share = f"{100 * f.wwr:.0f}%"
    if need is None:
        d.check(None, f"Glass is {share} of the walls. The table of the code ends at 70%",
                "ENS 2018, 3.2")
    else:
        ok = round(w.glass.light, 2) >= need
        d.check(ok or (None if gaps else False), f"The glass lets {100 * w.glass.light:.0f}% of "
                f"the light in. {100 * need:.0f}% is the least with glass on {share} of the walls",
                "ENS 2018, 3.2")


def _tables(d: Drawing, f: Found, shell: Shell, walls: str, roof: str) -> None:
    warm = f.retv is not None
    w = f.wish
    if warm:
        d.table("Heat by side", ["Side", "Walls, sq m", "Glass, sq m", "Through walls, W",
                                 "Glass, warmth, W", "Glass, sun, W", "W/sq m"],
                [[r["name"], round(r["area"], 1), round(r["glass"], 1),
                  *(round(v) for v in r["parts"]), round(math.fsum(r["parts"]) / r["area"], 1)]
                 for r in f.rows])
        d.table("Openings that let in most", ["Room", "Side", "Size, m", "Sun left, %", "W each"],
                [[h.name, WAYS[way(h.bearing)], f"{h.wide:.2f} x {h.high:.2f}", round(100 * left),
                  round(heat / h.count)] for h, left, heat in f.windows[:12]])
    else:
        d.table("Walls by side", ["Side", "Walls, sq m", "Glass, sq m", "U value, mean"],
                [[r["name"], round(r["area"], 1), round(r["glass"], 1),
                  round(r["ua"] / r["area"], 2)] for r in f.rows])
    now = f.retv if warm else f.u_mean
    better = changes(shell.walls, shell.holes, w)
    d.table("What one change would bring", ["Change", "W/sq m" if warm else "U value", "Less, %"],
            [["As it is", round(now, 2), ""], *(
                [n, round(v, 2), round(100 * (now - v) / now)] for n, v in better)])
    d.table("Taken", None, [
        ["Climate", CLIMATES[w.climate][0]],
        ["Latitude", "23.5 degrees north or above" if w.far_north else "South of 23.5 degrees"],
        ["Walls", f"{walls or 'typed'}, U {w.u_wall:.2f}"],
        ["Roof", f"{roof or 'typed'}, U {w.u_roof:.2f}"],
        ["Glass", f"SHGC {w.glass.shgc:.2f}, U {w.glass.u:.2f}, light {100 * w.glass.light:.0f}%"],
        ["Doors", f"U {w.u_panel:.2f}"],
        ["Outer walls counted, sq m", round(f.area, 1)],
        ["Glass of the walls, %", round(100 * f.wwr, 1)],
        *([["Carpet area, sq m", round(shell.carpet, 1)]] if shell.carpet else []),
        ["Points of ENS 2021 for walls", number(points(f), 1)]])


def _said(f: Found, b: Build, read: bool) -> list[str]:
    out = ["Rules: Eco-Niwas Samhita 2018, Bureau of Energy Efficiency. The edition of 2024 was "
           "not available here. Ask whether your state has made the code binding, from which plot "
           f"size ({PLOT} sq m in the code) and in which edition.",
           "The RETV is the mean heat over the cooling season. It is no electricity bill and does "
           "not size an air conditioner."]
    if f.wish.climate == COLD:
        out.pop()
    if read:
        out += [f"Not on a plan, so typed: floors of {b.tall:g} m, windows from {b.sill:g} to "
                f"{b.head:g} m, sunshades of {b.chajja:g} m, {b.floors} equal floor"
                f"{'' if b.floors == 1 else 's'}.",
                "Walls of stairs, lifts, lobbies and ducts are not counted (annexure 4). A court "
                "narrower than 3 m is taken as a duct. Side fins, recesses and other buildings "
                "are not seen, so real windows may get less sun.",
                "Doors to a balcony are taken as glass from 1.2 m width on." if b.doors == "auto"
                else "Doors to a balcony are taken as " + ("glass." if b.doors == "glass" else
                                                           "solid.")]
    else:
        out.append("A plain block for a first idea. Open the floor plan for the real windows.")
    return [*out, "An energy auditor or the architect must confirm the materials from the makers' "
            "sheets."]
