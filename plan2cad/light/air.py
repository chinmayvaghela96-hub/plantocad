"""Wind through the rooms of a flat: how often the air of each room changes in an hour.

Wind pressure on a wall: Swami and Chandra, Procedures for Calculating Natural Ventilation Airflow
Rates in Buildings, FSEC-CR-163-86, 1987 (the average for a face of a low building, also used by
EnergyPlus). From there too: the terrain (table 1-1) and what neighbours take away (2.6). Rooms
are joined by their doors; the pressure in each is found so that as much air comes in as goes out.

A room with openings to one side only gets little: 0.025 of the opening times the wind, BS 5925.
What is enough: IS 3362:1977, 4.3: 3 changes an hour in living and bed rooms, 6 in kitchens,
bathrooms and toilets. Warm air that rises is left out, as 5.1.1 of that standard allows for homes.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import numpy as np
import shapely
from shapely.geometry import Point, box

from ..model import DrawingError

if TYPE_CHECKING:
    from ..site.drawing import Drawing
    from ..site.rooms import Plan

DISCHARGE = 0.62  # of a sharp opening
ALONE = 0.025
CRACK = 0.01  # metres under a door that is shut
NEED = {"bed": 3, "living": 3, "work": 3, "room": 3, "kitchen": 6, "toilet": 6}
TERRAIN = {"flat": ("Flat land with few obstacles", 1.0, 0.15),
           "rural": ("Low buildings", 0.85, 0.20), "city": ("Town or city", 0.67, 0.25),
           "centre": ("Centre of a large city", 0.47, 0.35)}
AROUND = {"none": ("Nothing near", 1.0), "light": ("A few trees or a shed", 0.88),
          "some": ("Buildings within two house heights", 0.74),
          "dense": ("Built up on most sides", 0.57), "tight": ("Close on all sides", 0.31)}
WINDS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
FULL = {"N": "north", "NE": "north-east", "E": "east", "SE": "south-east", "S": "south",
        "SW": "south-west", "W": "west", "NW": "north-west"}


def pressure(angle: float, ratio: float) -> float:
    """Of a wall, in parts of the wind pressure at the eaves. ``angle``: degrees between the wind
    and the straight way onto the wall. ``ratio``: length of this wall over that of the next one."""
    a = math.radians(abs((angle + 180) % 360 - 180))
    g = math.log(ratio)
    s, c = math.sin(a / 2), math.cos(a / 2)
    return 0.6 * math.log(1.248 - 0.703 * s - 1.175 * math.sin(a) ** 2
                          + 0.131 * math.sin(2 * a * g) ** 3 + 0.769 * c
                          + 0.07 * g * g * s * s + 0.717 * c * c)


def speed(met: float, height: float, terrain: str) -> float:
    """Wind at a height, from that of an open station 10 m above the ground."""
    _, a, b = TERRAIN[terrain]
    return met * a * (height / 10) ** b


def balance(rooms: int, links: Sequence[tuple[int, int, float]], outside: Sequence[float]
            ) -> np.ndarray:
    """Flow of every link, from its first end to its second, in units of area times wind.

    ``links``: end, end, open area. An end below 0 is outside: -1 is the first of ``outside``, the
    pressure coefficients. The pressures make a convex function least, so there is one answer.
    """
    flow = np.zeros(len(links))
    reach = {r for a, b, area in links if area > 0 for r, o in ((a, b), (b, a)) if r >= 0 > o}
    more = True
    while more:
        more = False
        for a, b, area in links:
            if area > 0 and a >= 0 and b >= 0 and (a in reach) != (b in reach):
                reach |= {a, b}
                more = True
    index = {r: n for n, r in enumerate(sorted(reach))}
    used = [(k, a, b) for k, (a, b, area) in enumerate(links) if area > 0 and (
        a < 0 or a in index) and (b < 0 or b in index)]
    if not index:
        return flow
    # The drop of pressure over the openings is ends @ p + base.
    ends, base = np.zeros((len(used), len(index))), np.zeros(len(used))
    size = np.array([DISCHARGE * links[k][2] for k, *_ in used])
    for n, (_, a, b) in enumerate(used):
        for end, sign in ((a, 1), (b, -1)):
            if end < 0:
                base[n] += sign * outside[-end - 1]
            else:
                ends[n, index[end]] += sign
    p = np.full(len(index), float(np.mean(outside)))

    def through(p: np.ndarray, small: float) -> tuple[np.ndarray, np.ndarray]:
        """Flow of the openings and how fast it grows with the drop."""
        drop = ends @ p + base
        root = np.sqrt(np.maximum(np.abs(drop), small))
        steep = np.abs(drop) > small
        return size * np.where(steep, np.sign(drop) * root, drop / root), size * np.where(
            steep, 0.5 / root, 1 / root)
    # The root is steep at no pressure, which throws Newton's method off. So it is straight there at
    # first over a wide stretch, and then over ever shorter ones.
    for small in 10.0 ** np.arange(-1, -10, -1):
        f, grow = through(p, small)
        g = ends.T @ f
        for _ in range(60):
            if np.abs(g).max() < 1e-11:
                break
            step = np.linalg.solve(ends.T @ (ends * grow[:, None]), -g)
            # The flow along the step only grows: shorten it until little is left in its direction.
            part = 1.0
            while True:
                f, grow = through(p + part * step, small)
                new = ends.T @ f
                if part < 1e-6 or new @ step <= 0.5 * abs(g @ step):
                    break
                part /= 2
            p, g = p + part * step, new
    if np.abs(g).max() > 1e-6 * max(1.0, size.max()):
        raise DrawingError("The flow of air through these rooms could not be worked out.")
    flow[[k for k, *_ in used]] = f
    return flow


@dataclass(frozen=True)
class Hole:
    """An opening. ``to``: the room behind it, none for outside. ``normal``: outwards."""

    room: int
    to: int | None
    area: float  # that air can pass
    normal: tuple[float, float] = (0.0, 0.0)
    at: tuple[float, float] = (0.0, 0.0)
    kind: str = "window"


@dataclass(frozen=True)
class Space:
    name: str
    kind: str
    volume: float  # cu m


@dataclass(frozen=True)
class Wind:
    """All rooms with the wind from one side."""

    changes: list[float]  # in an hour
    alone: list[bool]  # the air comes and goes on one side only
    dirty: list[bool]  # what comes in comes only from a kitchen or a toilet
    flow: list[float]  # cu m an hour through every hole, from ``room`` to ``to``


@dataclass(frozen=True)
class Result:
    spaces: list[Space]
    holes: list[Hole]
    winds: dict[str, Wind]
    main: str
    met: float
    near: float  # m/s at the windows
    notes: list[str] = field(default_factory=list)


def _number(value: float, what: str, low: float, high: float) -> None:
    if not math.isfinite(value) or not low <= value <= high:
        raise DrawingError(f"{what} must be from {low:g} to {high:g}.")


def solve(spaces: Sequence[Space], holes: Sequence[Hole], size: tuple[float, float], *,
          north: float = 0, met: float = 2, main: str = "SW", height: float = 4.5,
          terrain: str = "city", around: str = "some") -> Result:
    """``size``: of the building along x and y, metres. ``north``: degrees from up, clockwise."""
    if terrain not in TERRAIN or around not in AROUND or main not in WINDS:
        raise DrawingError("Choose from the lists.")
    _number(met, "The wind, m/s,", 0.1, 30)
    _number(height, "The height of the windows above the ground, m,", 0.5, 30)
    _number(north, "North, degrees,", -360, 360)
    if not all(math.isfinite(v) and v > 0 for v in size):
        raise DrawingError("The size of the building is not known.")
    if not spaces or len(spaces) > 400 or len(holes) > 2000:
        raise DrawingError("Give 1 to 400 rooms.")
    near = speed(met, height, terrain)
    left = AROUND[around][1]
    out = [h for h in holes if h.to is None]
    links, n = [], 0
    for h in holes:
        if h.to is None:
            n += 1
        links.append((h.room, -n if h.to is None else h.to, h.area))
    winds = {}
    for k, name in enumerate(WINDS):
        a = math.radians(45 * k + north)
        come = np.array([math.sin(a), math.cos(a)])  # towards where the wind comes from
        outside = []
        for h in out:
            normal = np.array(h.normal) / (np.hypot(*h.normal) or 1)
            angle = math.degrees(math.acos(float(np.clip(normal @ come, -1, 1))))
            wide = abs(normal[0]) * size[1] + abs(normal[1]) * size[0]
            deep = abs(normal[0]) * size[0] + abs(normal[1]) * size[1]
            outside.append(pressure(angle, wide / deep))
        flow = balance(len(spaces), links, outside or [0.0]) * near * 3600 * left
        come_in, clean = np.zeros(len(spaces)), np.zeros(len(spaces))
        for h, f in zip(holes, flow):
            to, source = (h.to, h.room) if f > 0 else (h.room, h.to)
            if to is not None:
                come_in[to] += abs(f)
                if source is None or spaces[source].kind not in ("kitchen", "toilet"):
                    clean[to] += abs(f)
        changes, alone, dirty = [], [], []
        for i, s in enumerate(spaces):
            own = ALONE * math.fsum(h.area for h in out if h.room == i) * near * 3600 * left
            alone.append(own >= come_in[i])
            changes.append(max(own, come_in[i]) / s.volume)
            dirty.append(bool(come_in[i] > own and clean[i] < 0.2 * come_in[i]))
        winds[name] = Wind(changes, alone, dirty, [float(f) for f in flow])
    return Result(list(spaces), list(holes), winds, main, met, near)


def of_plan(plan: Plan, tall: float, opens: float, doors: bool
            ) -> tuple[list[Space], list[Hole], tuple[float, float], list[str]]:
    """Rooms and openings of a plan. ``opens``: part of a window that can be opened."""
    _number(tall, "The height of the rooms, m,", 2, 12)
    _number(opens, "The part of a window that opens", 0.05, 1)
    inside = [r for r in plan.rooms if r.kind not in ("outside", "shaft")]
    if not inside:
        raise DrawingError("No room was found in this plan.")
    number = {id(r): n for n, r in enumerate(inside)}
    x0, y0, x1, y1 = plan.filled.bounds
    solid = shapely.union_all([shapely.make_valid(plan.filled), *(r.shape for r in plan.rooms)])
    solid = shapely.union_all([shapely.Polygon(p.exterior) for p in shapely.get_parts(solid)
                               if p.geom_type == "Polygon"])
    tree = shapely.STRtree([r.shape for r in plan.rooms])
    holes, lost, shut, shafts = [], 0, 0, 0
    seen = set()
    for o in [*plan.openings, *(o for r in plan.rooms for o in r.openings)]:
        if id(o) in seen or o.shape.is_empty:
            continue
        seen.add(id(o))
        ring = np.array(o.shape.minimum_rotated_rectangle.exterior.coords)
        long = max(ring[1] - ring[0], ring[2] - ring[1], key=lambda v: float(np.hypot(*v)))
        thick = min(np.hypot(*(ring[1] - ring[0])), np.hypot(*(ring[2] - ring[1])))
        along = long / (np.hypot(*long) or 1)
        normal = np.array([-along[1], along[0]])
        c = np.array(o.shape.centroid.coords[0])
        sides = []
        for s in (1, -1):
            room = None
            for far in (0.1, 0.25, 0.45):
                at = Point(c + s * normal * (thick / 2 + far))
                hit = [i for i in tree.query(at, "intersects") if plan.rooms[i].shape.covers(at)]
                if hit:
                    room = plan.rooms[hit[0]]
                    break
            sides.append((room, solid.covers(Point(c + s * normal * (thick / 2 + 0.3))), s))
        (r1, in1, s1), (r2, in2, _) = sorted(sides, key=lambda t: id(t[0]) not in number)
        if r1 is None or id(r1) not in number:
            continue
        sill, head = o.heights
        area = o.width * (head - sill) * (opens if o.kind == "window" else 1)
        to = None
        if r2 is not None and id(r2) in number:
            to = number[id(r2)]
            wet = "toilet" in (r1.kind, r2.kind)
            if to == number[id(r1)]:
                continue
            if o.kind == "door" and (not doors or wet):
                area = o.width * CRACK
        elif r2 is not None and r2.kind == "shaft":
            shafts += 1
            continue
        elif r2 is None and in2:
            lost += 1
            continue
        elif o.kind == "door" and (r2 is None or not doors):
            shut += r2 is None
            area = o.width * CRACK
        holes.append(Hole(number[id(r1)], to, area, tuple(-s1 * normal), tuple(c), o.kind))
    if not any(h.to is None and h.area > 0.05 for h in holes):
        raise DrawingError("No window to the outside was found in this plan, so nothing can be "
                           "said about its air. Check the windows in the floor plan first.")
    notes = []
    if lost:
        notes.append(f"{lost} openings lead to a place the plan does not name. They count as shut.")
    if shafts:
        notes.append(f"{shafts} openings to a shaft count as shut: how a shaft draws is not known.")
    if shut:
        notes.append("Doors to the outside without a balcony count as shut.")
    if any(r.kind == "outside" for r in plan.rooms):
        notes.append("Balconies and yards count as open air. A deep or glazed one takes wind away.")
    return ([Space(r.name or "Room", r.kind, r.shape.area * tall) for r in inside], holes,
            (x1 - x0, y1 - y0), notes)


def one_room(width: float, depth: float, tall: float, front: float, back: float
             ) -> tuple[list[Space], list[Hole], tuple[float, float]]:
    """A free room with openings, sq m that air can pass, in the wall below and in that above."""
    for v, what in ((width, "The width"), (depth, "The depth"), (tall, "The height")):
        _number(v, f"{what} of the room, m,", 1, 100)
    _number(front, "The opening in front, sq m,", 0.01, width * tall)
    _number(back, "The opening behind, sq m,", 0, width * tall)
    holes = [Hole(0, None, front, (0, -1), (width / 2, 0))]
    if back:
        holes.append(Hole(0, None, back, (0, 1), (width / 2, depth)))
    return [Space("Room", "room", width * depth * tall)], holes, (width, depth)


def effective(ratio: float, oblique: bool = False) -> float:
    """K of IS 3362, Fig. 1, read from the curve, for two openings in opposite walls."""
    steps = (1, 1.5, 2, 2.5, 3, 4, 5, 6)
    values = (0.30, 0.345, 0.375, 0.395, 0.40, 0.405, 0.41, 0.415) if oblique else (
        0.60, 0.70, 0.755, 0.79, 0.81, 0.82, 0.83, 0.84)
    return float(np.interp(max(ratio, 1 / ratio), steps, values))


def _color(changes: float, need: float) -> str:
    return "#f0c9b8" if changes < need else "#d3e7f3" if changes < 3 * need else "#a9d0ea"


def draw(r: Result, plan: Plan | None = None, size: tuple[float, float] = (0, 0)) -> Drawing:
    from ..site import comply
    from ..site.drawing import INK, Drawing

    now = r.winds[r.main]
    known = {i for h in r.holes for i in (h.room, h.to)}
    told = [f"{c:,.0f} an hour" if c >= 10 else f"{c:,.1f} an hour" for c in now.changes]
    if plan is None:
        w, d = size
        out = Drawing((-2.5, -2.5, w + 2.5, d + 2.5), "Wind through the room")
        out.area(box(-0.2, -0.2, w + 0.2, d + 0.2), "A-WALL", "#8a8f94")
        out.area(box(0, 0, w, d), "AIR", _color(now.changes[0], 3))
        for h in r.holes:
            x, y = h.at
            half = min(h.area / 1.2, 0.95 * w) / 2
            out.area(box(x - half, y - 0.2, x + half, y) if h.normal[1] < 0 else
                     box(x - half, y, x + half, y + 0.2), "A-GLAZ", "#ffffff", INK)
    else:
        inside = [q for q in plan.rooms if q.kind not in ("outside", "shaft")]
        shapes = [q.shape for q in inside]
        says = {id(q): told[n] for n, q in enumerate(inside) if n in known}
        out = comply._sheet(plan, "Wind through the rooms", [
            (s, "AIR", _color(c, NEED[q.kind]) if q.kind in NEED and n in known else "#eceff1")
            for n, (s, q, c) in enumerate(zip(shapes, r.spaces, now.changes))], says)
    out.colors = out.colors | {"AIR": 4, "WIND": 5}
    most = max((abs(f) for f in now.flow), default=0) or 1
    for h, f in zip(r.holes, now.flow):
        if abs(f) < 0.03 * most:
            continue
        n = np.array(h.normal) * (1 if f > 0 else -1)
        long = 0.35 + 0.75 * math.sqrt(abs(f) / most)
        a, b = np.array(h.at) - n * long / 2, np.array(h.at) + n * long / 2
        side = np.array([-n[1], n[0]])
        out.line([a, b], "WIND", "#1259c3", 0.5)
        out.line([b - 0.16 * n + 0.11 * side, b, b - 0.16 * n - 0.11 * side], "WIND", "#1259c3",
                 0.5)
    if plan is None:
        out.text((size[0] / 2, size[1] / 2), told[0], "WIND", 3.5, bold=True)
    judged = [(n, q) for n, q in enumerate(r.spaces) if q.kind in NEED and n in known]
    blind = [q.name for n, q in enumerate(r.spaces) if q.kind in NEED and n not in known]
    low = [(n, q) for n, q in judged if now.changes[n] < NEED[q.kind]]
    out.check(not low, f"{len(judged) - len(low)} of {len(judged)} rooms get enough air with wind "
              f"from the {FULL[r.main]}", "Too little: " + ", ".join(
                  f"{q.name} {now.changes[n]:.1f} of {NEED[q.kind]}" for n, q in low[:6]) if low
              else "3 changes an hour in living and bed rooms, 6 in kitchens and toilets")
    if blind:
        out.check(None, f"{len(blind)} rooms are not judged", "No window or door of theirs was "
                  "read: " + ", ".join(blind[:6]))
    never = [q.name for n, q in judged
             if all(w.changes[n] < NEED[q.kind] for w in r.winds.values())]
    if never:
        out.check(False, f"{len(never)} rooms never get enough", ", ".join(never[:6]) +
                  ". Whatever side the wind comes from: give them a second opening or a fan.")
    spoiled = [q.name for n, q in judged if now.dirty[n] and q.kind not in ("kitchen", "toilet")]
    if spoiled:
        out.check(False, "Air comes in through a kitchen or toilet", ", ".join(spoiled[:6]))
    out.table("Changes of air in an hour", ["Room", "Needs", *WINDS], [
        [q.name, NEED.get(q.kind, "–"), *(f"{r.winds[w].changes[n]:.1f}" if n in known else "–"
                                          for w in WINDS)]
        for n, q in enumerate(r.spaces)])
    out.tables[-1]["wide"] = True
    out.table("Wind", None, [["At the station, 10 m high", f"{r.met:g} m/s"],
                             ["At the windows", f"{r.near:.2f} m/s"],
                             ["Drawn", f"From the {FULL[r.main]}"]])
    out.notes.extend(r.notes)
    out.notes.extend([
        "A steady wind and open windows. On a still day there is far less air: do not size a "
        "kitchen or a toilet on wind alone.",
        "Pressures are averages over a face of a box-shaped building of up to three floors. "
        "Corners, courtyards and high buildings behave in other ways.",
        "Tried against three measured days in a real house (FSEC 1987): from 11% too low to 1% "
        "too high. That is one house, so take the numbers as a guide.",
        "Rooms with one open side: only a small exchange, 0.025 of opening times wind."])
    return out
